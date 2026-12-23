import datetime, html, json, re, sys, urllib.request, urllib.robotparser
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
    res = {"nome": nome, "vagas": [], "carreiras": "", "falha": False}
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
    for url in list(dict.fromkeys(paginas))[:3]:
        try:
            achados += links(url, baixar(url))
            res["carreiras"] = res["carreiras"] or url
        except Exception as e:
            print(f"{nome}: {url} falhou ({e})")
            res["falha"] = True
    vagas = {}
    for u, r in achados:
        if VAGA.search(u) and "haven-t-found" not in u:
            t = titulo(u, r)
            vagas[u] = {"titulo": t.replace("<", ""), "area": area(t), "url": u.replace('"', "%22")}
    res["vagas"] = list(vagas.values())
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
