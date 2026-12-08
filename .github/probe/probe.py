"""Temporary check run on GitHub's servers (removed before the PR): do HiBob job links open the job?"""
import re
import subprocess

import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
jobs = requests.get("https://xanadu.careers.hibob.com/api/job-ad", headers={**UA, "companyidentifier": "xanadu"},
                    timeout=30).json()["jobAdDetails"]
print("keys:", sorted(jobs[0].keys()))
for k, v in jobs[0].items():
    if isinstance(v, str) and ("http" in v.lower() or "url" in k.lower() or "link" in k.lower()):
        print("   ", k, "=", v[:150])


def render(url):
    out = subprocess.run(["google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu",
                          "--virtual-time-budget=20000", "--dump-dom", url], capture_output=True, text=True, timeout=120)
    return out.stdout


home = render("https://xanadu.careers.hibob.com/")
print("home rendered:", len(home), "bytes")
links = sorted(set(re.findall(r'href="([^"]*)"', home)))
print("home links:", [l for l in links if "job" in l.lower()][:15])
for j in jobs[:2]:
    for url in [f"https://xanadu.careers.hibob.com/jobs/{j['id']}"]:
        dom = render(url)
        print(url, "->", len(dom), "bytes; title on page:", j["title"] in dom)
