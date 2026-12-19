import argparse,base64,os,re,json,time,http.client,mimetypes,threading
from pathlib import Path
from urllib.parse import urlsplit,unquote
from playwright.sync_api import sync_playwright
from concurrent.futures import ThreadPoolExecutor
ROOT=Path(__file__).parent.resolve()
ORIGIN='http://127.0.0.1:8977'
def serve(route,folder):
    url=urlsplit(route.request.url)
    if url.scheme!='http' or url.netloc!='127.0.0.1:8977' or route.request.method!='GET':return route.abort()
    p=(folder/(unquote(url.path).lstrip('/') or 'index.html')).resolve()
    if not p.is_relative_to(folder) or not p.is_file():return route.abort()
    route.fulfill(path=p,headers={'Content-Security-Policy':"default-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' blob: 'wasm-unsafe-eval'; connect-src 'self' blob:; form-action 'none'; object-src 'none'"})
def api_key():
    return next(line.split('=',1)[1].strip().strip("\"'") for line in Path(os.environ['DOT_ENV']).read_text().splitlines() if line.startswith('LLM_API_KEY='))
