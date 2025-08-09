import os
import io
import tarfile
import json
import tempfile
import asyncio
import base64
from typing import List

import docker
from fastapi import FastAPI, UploadFile, File
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from groq import Groq

# ----------------------------
# Load environment variables
# ----------------------------
load_dotenv()
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL_DEFAULT = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

if not GROQ_API_KEY:
    raise RuntimeError("Missing GROQ_API_KEY in environment. Please set it in .env")

# Groq client
_groq_client = Groq(api_key=GROQ_API_KEY)

def groq_chat(messages, model: str = GROQ_MODEL_DEFAULT, temperature: float = 0.2, max_tokens: int = 1500) -> str:
    """Call Groq chat API and return the content string."""
    resp = _groq_client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return resp.choices[0].message.content

# ---------------------------------
# Docker-backed Python code runner
# ---------------------------------
_docker_client = None

def _get_docker_client():
    """Initialize Docker client and ensure python:3.11 image is available."""
    global _docker_client
    if _docker_client is None:
        _docker_client = docker.from_env()
        try:
            _docker_client.images.get("python:3.11")
        except docker.errors.ImageNotFound:
            _docker_client.images.pull("python:3.11")
    return _docker_client

def call_python_script(script: str, timeout_sec: int = 90) -> str:
    """
    Run Python code in an isolated python:3.11 Docker container.
    Returns stdout as a UTF-8 string.
    """
    client = _get_docker_client()

    tarstream = io.BytesIO()
    with tarfile.open(fileobj=tarstream, mode="w") as tar:
        script_bytes = script.encode("utf-8")
        tarinfo = tarfile.TarInfo(name="script.py")
        tarinfo.size = len(script_bytes)
        tar.addfile(tarinfo, io.BytesIO(script_bytes))
    tarstream.seek(0)

    container = client.containers.create(
        "python:3.11",
        command="sleep infinity",
        detach=True,
    )
    try:
        container.start()
        container.put_archive(path="/tmp", data=tarstream.read())
        exec_id = client.api.exec_create(container.id, cmd="python /tmp/script.py")
        output = client.api.exec_start(exec_id, detach=False, stream=True)
        collected = b"".join(chunk for chunk in output)
        return collected.decode("utf-8", errors="replace")
    finally:
        try:
            container.remove(force=True)
        except Exception:
            pass

# ----------------------------
# FastAPI setup
# ----------------------------
app = FastAPI(title="TDS Project 2 API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

README_HINT = "POST multipart: questions.txt (required) + optional files; returns the answer in the requested format."

@app.get("/")
def root():
    return PlainTextResponse(README_HINT)

@app.post("/")
async def api(files: List[UploadFile] = File(...)):
    timeout_sec = int(os.getenv("AGENT_TIMEOUT_SEC", "170"))
    try:
        return await asyncio.wait_for(handle_request(files), timeout=timeout_sec)
    except asyncio.TimeoutError:
        return JSONResponse({"error": "Timed out"}, status_code=504)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

async def handle_request(files: List[UploadFile]):
    # Extract questions.txt
    qfile = next((f for f in files if f.filename and f.filename.lower().endswith("questions.txt")), None)
    if not qfile:
        return JSONResponse({"error": "questions.txt is required"}, status_code=400)

    attachments = [f for f in files if f is not qfile]

    with tempfile.TemporaryDirectory() as workdir:
        # Save questions.txt
        qpath = os.path.join(workdir, "questions.txt")
        with open(qpath, "wb") as w:
            w.write(await qfile.read())

        saved_files = []
        for f in attachments:
            dst = os.path.join(workdir, f.filename)
            with open(dst, "wb") as w:
                w.write(await f.read())
            saved_files.append(dst)

        question_text = open(qpath, "r", encoding="utf-8", errors="ignore").read()

        # 1) Planning step via Groq
        system_msg = (
            "You are a data analyst agent. Read the question and local files, then respond with ONLY a JSON object:\n"
            '{"steps":[...],'
            '"python_blocks":[{"filename":"run1.py","code":"..."}],'
            '"final_format":"array|object",'
            '"postprocess_instructions":"..."}'
        )
        user_msg = (
            f"Question:\n{question_text}\n"
            f"Working dir: {workdir}\nFiles: {', '.join(os.path.basename(p) for p in saved_files)}\n"
            "Return strictly the planning JSON. No prose."
        )

        planning_json = groq_chat(
            messages=[{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}],
            temperature=0.1,
            max_tokens=1200,
        )

        try:
            plan = json.loads(planning_json)
        except Exception:
            plan = {"steps": [], "python_blocks": [{"filename": "run.py", "code": planning_json}], "final_format": "array"}

        # 2) Run Python blocks
        interim = {}
        for i, block in enumerate(plan.get("python_blocks", [])):
            code = block.get("code", "")
            safe_cd = f"import os\nos.chdir({json.dumps(workdir)})\n"
            out = call_python_script(safe_cd + code)

            # If output file like output.png exists, encode it
            image_path = os.path.join(workdir, "output.png")
            if os.path.exists(image_path):
                with open(image_path, "rb") as imgf:
                    b64_img = base64.b64encode(imgf.read()).decode("utf-8")
                interim["image_base64"] = b64_img

            try:
                data = json.loads(out.strip())
                if isinstance(data, dict):
                    interim.update(data)
                else:
                    interim[f"block_{i}_raw"] = out
            except Exception:
                interim[f"block_{i}_raw"] = out

        # 3) Assemble final answer
        assembler_system = (
            "Given the question and interim JSON, return ONLY the final answer in the requested format. No prose."
        )
        assembler_user = json.dumps({
            "question": question_text,
            "interim": interim,
            "expected_format": plan.get("final_format", "array"),
            "postprocess_instructions": plan.get("postprocess_instructions", "")
        })

        final_text = groq_chat(
            messages=[{"role": "system", "content": assembler_system}, {"role": "user", "content": assembler_user}],
            temperature=0.0,
            max_tokens=1000,
        )

        try:
            return JSONResponse(json.loads(final_text))
        except Exception:
            return JSONResponse(interim)  # fallback returns interim results

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("app:app", host="0.0.0.0", port=port)
