import json, base64

with open("result.json", "r") as f:
    data = json.load(f)

b64_img = data[3]["scatterplot"]

# Add missing padding if needed
missing_padding = len(b64_img) % 4
if missing_padding:
    b64_img += "=" * (4 - missing_padding)

with open("output.png", "wb") as img:
    img.write(base64.b64decode(b64_img))

print("Image saved as output.png")
