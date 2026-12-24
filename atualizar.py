import datetime, html, json, re, sys, threading, urllib.request, urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

AGENTE = "portal-vagas-bot"
# Páginas de vagas já conhecidas. Acrescente aqui as que descobrir: "Nome exato": "endereço"
FONTES = {"Kokku": "https://kokkugames.factorialhr.com/",
          "Nuuvem": "https://careers.nuuvem.com/"}
CARREIRA = re.compile(r"venha|junte[- ]se|oportunidades|recruitee\.com|carreira|career|vagas|\bjobs?\b|trabalhe|join[- ]?us|work[- ]with|gupy\.io|inhire\.app|factorialhr|greenhouse\.io|lever\.co", re.I)
VAGA = re.compile(r"/job_posting/[\w-]+|gupy\.io/jobs?/\d+|greenhouse\.io/[\w-]+/jobs/\d+|jobs\.lever\.co/[\w-]+/[0-9a-f-]{36}|inhire\.app/vagas/[\w-]+|(?:recruitee\.com|careers\.nuuvem\.com)/o/[\w-]+", re.I)

def baixar(url):
    partes = urlparse(url)
    robos = urllib.robotparser.RobotFileParser()
    try:
        pedido = urllib.request.Request(f"{partes.scheme}://{partes.netloc}/robots.txt", headers={"User-Agent": AGENTE})
        robos.parse(urllib.request.urlopen(pedido, timeout=10).read().decode("utf-8", "ignore").splitlines())
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        robos.parse([])
    if not robos.can_fetch(AGENTE, url):
        raise PermissionError("bloqueado pelo robots.txt")
    pedido = urllib.request.Request(url, headers={"User-Agent": AGENTE})
    with urllib.request.urlopen(pedido, timeout=15) as r:
        return r.read(3_000_000).decode("utf-8", "ignore")

NAVEGADORES = threading.Semaphore(3)
ANUNCIO = re.compile(r"^\W*(vagas? (abertas? )?(para|de)\b|estamos contratando|contrata-se|we(.re| are) hiring)", re.I)

def renderizar(url):
    """Abre a página em um navegador, para ler o que é montado por JavaScript."""
    from playwright.sync_api import sync_playwright
    with NAVEGADORES, sync_playwright() as p:
        navegador = p.chromium.launch()
        try:
            aba = navegador.new_page(user_agent=AGENTE)
            aba.goto(url, timeout=30000)
            aba.wait_for_timeout(3000)
            return aba.content()
        finally:
            navegador.close()

def carregar(url):
    texto = baixar(url)  # confere o robots.txt antes de abrir o navegador
    try:
        return renderizar(url)
    except Exception as e:
        print(f"{url}: sem JavaScript ({e})")
        return texto

def anuncios(url, texto):
    """Linhas de texto que parecem anunciar uma vaga. Precisam de conferência."""
    texto = re.sub(r"<(script|style)\b.*?</\1>", " ", texto, flags=re.S | re.I)
    for linha in re.sub(r"<[^>]+>", "\n", texto).split("\n"):
        linha = " ".join(html.unescape(linha).split())
        if 8 < len(linha) < 120 and ANUNCIO.search(linha):
            yield linha.replace("<", "")

BANCO = re.compile(r"banco[- ]de[- ](talentos|curr[íi]culos)|talent[- ](pool|bank)|talents.{0,8}bank|open[- ]application|candidatura[- ]espont|envie (o )?seu curr[íi]culo", re.I)

def tem_banco(texto):
    texto = re.sub(r"<(script|style)\b.*?</\1>", " ", texto, flags=re.S | re.I)
    visivel = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", texto)).split())
    enderecos = " ".join(re.findall(r'href=["\']([^"\']+)', texto))
    return bool(BANCO.search(visivel + " " + enderecos))

CARGO = re.compile(r"\b(desenvolvedor|developer|programad|programmer|engineer|engenheir|designer|artista?|animador|animator|producer|produtor|analista|analyst|est[áa]gi|intern|gerente|manager|writer|roteirista|tester)", re.I)
CAMINHO = re.compile(r"/(vagas?|jobs?|careers?|carreiras?|positions?|openings?)/[\w-]{4,}", re.I)

def generica(url, rotulo):
    """Link com cara de vaga: nome de cargo no texto e endereço dentro de vagas/jobs/careers."""
    return bool("linkedin.com" not in url and len(rotulo) < 100 and CARGO.search(rotulo) and CAMINHO.search(url))

def links(base, texto):
    for href, rotulo in re.findall(r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', texto, re.S | re.I):
        rotulo = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", rotulo)).split())
        url = urljoin(base, html.unescape(href))
        if url.startswith("http"):
            yield url, rotulo

def area(t):
    for padrao, nome in [(r"\bqa\b|test", "QA"), (r"produc|produt", "Produção"), (r"art|design|ui|ux|anima", "Arte e design"), (r"develop|desenvolv|program|engineer|engenh", "Programação")]:
        if re.search(padrao, t, re.I):
            return nome
    return "Outras"

def titulo(url, rotulo):
    if rotulo and not re.fullmatch(r"(apply( now)?|candidate-se|ver vaga|saiba mais)", rotulo, re.I):
        return rotulo[:100]
    fim = url.split("?")[0].rstrip("/").split("/")[-1]
    return re.sub(r"-\d+$", "", fim).replace("-talent-pool", "").replace("-", " ").title()

def verificar(empresa):
    nome, site = empresa
    res = {"nome": nome, "vagas": [], "carreiras": "", "banco": "", "falha": False}
    inicio = FONTES.get(nome) or (f"https://{site}" if site else "")
    if not inicio:
        return res
    try:
        primeira = list(links(inicio, baixar(inicio)))
    except Exception as e:
        print(f"{nome}: falhou ({e})")
        res["falha"] = True
        return res
    paginas = [u for u, r in primeira if CARREIRA.search(u + " " + r) and not VAGA.search(u)]
    if VAGA.search(inicio) is None and nome in FONTES:
        res["carreiras"] = inicio
    achados = list(primeira)
    if nome in FONTES:
        paginas.insert(0, inicio)
    possiveis = {}
    fila = list(dict.fromkeys(paginas))[:3]
    for url in fila:  # a fila pode crescer com um segundo nível
        if "linkedin.com" in url:  # só mostra o link, sem coletar
            res["carreiras"] = res["carreiras"] or url
            continue
        try:
            texto = carregar(url)
            novos = list(links(url, texto))
            achados += novos
            for u, t in novos:
                if len(fila) < 6 and u not in fila and CARREIRA.search(u + " " + t) and not VAGA.search(u) and not generica(u, t):
                    fila.append(u)
            if not res["banco"] and tem_banco(texto):
                res["banco"] = url.replace('"', "%22")
            for linha in anuncios(url, texto):
                possiveis[linha] = {"titulo": f"Possível vaga (conferir): {linha}", "area": area(linha), "url": url.replace('"', "%22")}
            res["carreiras"] = res["carreiras"] or url
        except Exception as e:
            print(f"{nome}: {url} falhou ({e})")
            res["carreiras"] = res["carreiras"] or url
            res["falha"] = res["falha"] or not isinstance(e, PermissionError)
    vagas = {}
    for u, r in achados:
        if (VAGA.search(u) or generica(u, r)) and "haven-t-found" not in u:
            t = titulo(u, r)
            vagas[u] = {"titulo": t.replace("<", ""), "area": area(t), "url": u.replace('"', "%22")}
    res["vagas"] = list(vagas.values()) or list(possiveis.values())[:5]
    return res

def main():
    pagina = open("index.html", encoding="utf-8").read()
    lista = re.search(r"const M=`(.*?)`", pagina, re.S).group(1)
    empresas = [x.split(",", 1) for x in lista.split(";")]
    with ThreadPoolExecutor(8) as grupo:
        res = list(grupo.map(verificar, empresas))
    falhas = sum(r["falha"] for r in res)
    if falhas > len(res) / 2:
        sys.exit("Mais da metade dos sites falhou. Nada foi publicado.")
    hoje = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    with open("vagas.json", "w", encoding="utf-8") as f:
        json.dump({"data": hoje.strftime("%d/%m/%Y"), "falhas": falhas, "empresas": res}, f, ensure_ascii=False)
    print(len(res), "empresas;", sum(bool(r["vagas"]) for r in res), "com vagas;", falhas, "com falha")

if __name__ == "__main__":
    main()
