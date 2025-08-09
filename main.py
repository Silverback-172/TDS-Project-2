from fastapi import FastAPI, File, UploadFile
from fastapi.responses import JSONResponse
import base64
import io
import matplotlib.pyplot as plt

app = FastAPI()

@app.post("/")
async def process_file(files: UploadFile = File(...)):
    # 1️⃣ Read uploaded file
    contents = await files.read()
    # Simulate some results from the file
    count = 5
    earliest = "Avatar"
    correlation = -0.96

    # 2️⃣ Create a sample scatter plot for testing
    fig, ax = plt.subplots()
    ax.scatter([1, 2, 3], [4, 5, 6])
    ax.set_title("Sample Scatterplot")

    # Save figure to memory buffer
    buf = io.BytesIO()
    plt.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)

    # 3️⃣ Encode image to Base64
    b64_img = base64.b64encode(buf.read()).decode("utf-8")

    # 4️⃣ Return **full JSON** (no truncation)
    return JSONResponse(content=[count, earliest, correlation, b64_img])
