"""Verificação visual do teleprompter (spec 0010 do gatti-harness). Sem LLM.

Uso: python .github/scripts/conferir_visual.py --raiz . --saida prints
Sobe um servidor local, abre cada .html em 375 px e no tablet deitado (1280x800), tira print e falha se:
- link ou recurso local der 404;
- houver erro de JavaScript na página;
- houver rolagem horizontal em 375 px (layout estourado);
- uma âncora interna (#id) apontar para um id que não existe.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import socketserver
import sys
import threading
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

LARGURAS = {"celular": (375, 812), "tablet": (1280, 800)}


def _servidor(raiz: Path) -> tuple[socketserver.TCPServer, str]:
    class Silencioso(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k):
            pass

    handler = functools.partial(Silencioso, directory=str(raiz))
    srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"


def conferir(raiz: Path, saida: Path) -> list[str]:
    paginas = sorted(p.relative_to(raiz).as_posix() for p in raiz.rglob("*.html")
                     if ".git" not in p.parts and "node_modules" not in p.parts)
    saida.mkdir(parents=True, exist_ok=True)
    problemas: list[str] = []
    srv, base = _servidor(raiz)
    try:
        with sync_playwright() as pw:
            nav = pw.chromium.launch()
            for pag in paginas:
                for nome, (w, h) in LARGURAS.items():
                    ctx = nav.new_context(viewport={"width": w, "height": h})
                    # Blocos que só aparecem ao rolar (IntersectionObserver): para o print de página inteira,
                    # todo elemento observado é tratado como visível.
                    ctx.add_init_script("""(() => {
                        const Orig = window.IntersectionObserver;
                        if (!Orig) return;
                        window.IntersectionObserver = class {
                            constructor(cb) { this.cb = cb; }
                            observe(el) { setTimeout(() => this.cb([{ target: el, isIntersecting: true,
                                intersectionRatio: 1, boundingClientRect: el.getBoundingClientRect() }], this), 0); }
                            unobserve() {} disconnect() {} takeRecords() { return []; }
                        };
                    })();""")
                    page = ctx.new_page()
                    erros_js: list[str] = []
                    falhas: list[str] = []
                    page.on("pageerror", lambda e: erros_js.append(str(e)))
                    page.on("response", lambda r: falhas.append(f"{r.status} {r.url}")
                            if r.status >= 400 and r.url.startswith(base) else None)
                    page.goto(base + pag, wait_until="networkidle")
                    page.wait_for_timeout(400)
                    page.screenshot(path=str(saida / f"{pag.replace('/', '_')}-{nome}.png"), full_page=True)
                    for e in erros_js:
                        problemas.append(f"{pag} [{nome}]: erro de JavaScript: {e[:200]}")
                    for f in falhas:
                        problemas.append(f"{pag} [{nome}]: recurso com erro: {f}")
                    if nome == "celular":
                        larg = page.evaluate("document.documentElement.scrollWidth")
                        if larg > w + 1:
                            problemas.append(f"{pag} [celular]: rolagem horizontal ({larg}px numa tela de {w}px)")
                    if nome == "tablet":
                        hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))")
                        for href in sorted(set(hrefs)):
                            if href.startswith("#"):
                                alvo = href[1:]
                                if alvo and not page.evaluate("id => !!document.getElementById(id)", alvo):
                                    problemas.append(f"{pag}: âncora sem destino: {href}")
                                continue
                            url = urljoin(base + pag, href)
                            if urlparse(url).netloc != urlparse(base).netloc:
                                continue
                            resp = ctx.request.get(url)
                            if resp.status >= 400:
                                problemas.append(f"{pag}: link quebrado ({resp.status}): {href}")
                    ctx.close()
            nav.close()
    finally:
        srv.shutdown()
    print(f"Páginas conferidas: {len(paginas)} · prints em {saida}")
    return problemas


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raiz", type=Path, default=Path("."))
    ap.add_argument("--saida", type=Path, default=Path("prints"))
    a = ap.parse_args(argv)
    problemas = conferir(a.raiz.resolve(), a.saida)
    for p in problemas:
        print(f"::error::{p}")
    print("Nenhum problema visual." if not problemas else f"{len(problemas)} problema(s).")
    return 1 if problemas else 0


if __name__ == "__main__":
    sys.exit(main())
