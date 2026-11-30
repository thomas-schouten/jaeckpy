import json
import requests

PRINT_URL = "https://maps.zh.ch/print/create.json"

class PrintClient:

    def render(self, template, x, y, scale, out_path):

        payload = json.loads(json.dumps(template))  # deep copy

        payload["pages"][0]["center"] = [x, y]
        payload["pages"][0]["scale"] = scale

        r = requests.post(PRINT_URL, json=payload, timeout=120)

        if r.status_code != 200:
            raise RuntimeError(r.text)

        pdf_url = r.json()["getURL"]

        pdf = requests.get(pdf_url, timeout=120)
        pdf.raise_for_status()

        out_path.write_bytes(pdf.content)