import requests
import base64

# Send the file to FastAPI
with open("questions.txt", "rb") as f:
    response = requests.post(
        "http://127.0.0.1:8000/",
        files={"files": f}
    )

# Make sure response is OK
response.raise_for_status()

# Parse JSON
data = response.json()
count, earliest, correlation, b64_img = data

# Debug: show info
print(f"Count: {count}")
print(f"Earliest: {earliest}")
print(f"Correlation: {correlation}")
print(f"Base64 length: {len(b64_img)}")
print(f"Ends with: {b64_img[-10:]}")

# Decode Base64 and save PNG
with open("output.png", "wb") as img:
    img.write(base64.b64decode(b64_img))

print("✅ Image saved as output.png")
