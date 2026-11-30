import requests

GEOCODING_URL = "https://api3.geo.admin.ch/rest/services/api/SearchServer"

def geocode(address: str):
    r = requests.get(GEOCODING_URL, params={
        "searchText": address,
        "type": "locations",
        "origins": "address",
        "sr": "2056",
        "limit": 1,
    })
    r.raise_for_status()

    attrs = r.json()["results"][0]["attrs"]

    return float(attrs["x"]), float(attrs["y"]), attrs["label"]