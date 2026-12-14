#!/usr/bin/env python3
"""Testes automáticos do overlay na Topologia 3 (sem CORE, tudo em 127.10.0.x).

Uso:
    python3 tests/test_scenarios.py [pasta_de_logs]
    ONLY=t6 python3 tests/test_scenarios.py        (só um teste)

Overlay: S1 (filmeA, filmeB), S2 (filmeB, filmeC), O1..O5.
Clientes e o seu onode (como no CORE): C1->O2, C2->O3, C3->O4, C4->O5.
No fim é escrito um resumo em <pasta>/resultados.md (útil para o relatório).
"""

import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from local_overlay import TODOS, LocalOverlay  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from comum.config import HEARTBEAT as HB  # noqa: E402  (os tempos de espera escalam com ele)
CFG = os.path.join(ROOT, "configs", "overlay_topo3.json")
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "tests", "logs")
ONODE_DE = {"C1": "O2", "C2": "O3", "C3": "O4", "C4": "O5"}

results = []


def check(test, cond, desc):
    results.append((test, bool(cond), desc))
    print(f"  [{'PASS' if cond else 'FAIL'}] {desc}", flush=True)


def fnum(x):
    return float(re.sub(r"[^0-9.]", "", x or "0") or 0)


def setup(name):
    o = LocalOverlay(CFG, os.path.join(OUT, name))
    o.start_bootstrapper()
    o.start("S1", "servidor.py", "filmeA", "filmeB")
    o.start("S2", "servidor.py", "filmeB", "filmeC")
    for n in ("O1", "O2", "O3", "O4", "O5"):
        o.start(n)
    return o


def client(o, name, stream):
    o.start_cliente(name, ONODE_DE[name], stream)


def nome_servidor(o, fonte):
    """O cliente só vê o SSRC do RTP (aleatório em cada arranque do servidor). Cada
    servidor escreve no log o SSRC de cada stream; o teste procura-o lá."""
    for n in o.ip:
        if n.startswith("S") and f"(SSRC {fonte})" in o.log(n):
            return n
    return fonte


def healthy(o, name, min_fps=15):
    s = o.last_stats(name)
    return s is not None and fnum(s["fps"]) >= min_fps


def linha_rota(o, no, fluxo):
    """Linha da tabela de rotas do nó para o fluxo (ex.: 'S1/filmeA')."""
    return next((l for l in o.ottctl(no, "rotas").splitlines() if l.startswith(fluxo + " ")), "")


def origem(o, no, fluxo):
    linha = linha_rota(o, no, fluxo)
    return linha.split()[1] if linha else None


# ---------------------------------------------------------------------------

def t1_basico():
    print("T1: entrega básica, 2 servidores x 2 streams (filmeB nos dois), 4 clientes")
    o = setup("t1")
    for c, s in (("C1", "filmeA"), ("C2", "filmeB"), ("C3", "filmeC"), ("C4", "filmeB")):
        client(o, c, s)
    time.sleep(9)
    for c in ("C1", "C2", "C3", "C4"):
        s = o.last_stats(c)
        check("T1", s and fnum(s["fps"]) >= 18 and s["perdas"] == "0",
              f"{c} (onode {ONODE_DE[c]}) a ver {s and s['stream']} do servidor "
              f"{s and nome_servidor(o, s['fonte'])}: fps={s and s['fps']} perdas={s and s['perdas']}")
    o.stop_all()


def t2_arvore():
    print("T2: árvore partilhada (4 clientes no filmeA, que só o S1 tem)")
    o = setup("t2")
    for c in ("C1", "C2", "C3", "C4"):
        client(o, c, "filmeA")
    time.sleep(8)
    dests = (linha_rota(o, "S1", "S1/filmeA").split() + ["-"] * 5)[4].split(",")
    check("T2", all(healthy(o, c) for c in ("C1", "C2", "C3", "C4")), "os 4 clientes recebem o filmeA")
    check("T2", 0 < len(dests) < 4, f"o S1 envia só {len(dests)} cópia(s) ({','.join(dests)}) para 4 clientes")
    with open(os.path.join(OUT, "t2", "tabelas.txt"), "w") as f:
        for n in ("S1", "O1", "O2", "O3", "O4", "O5", "S2"):
            f.write(f"== {n}\n{o.ottctl(n, 'rotas')}\n")
    o.stop_all()


def _falha_de_relay(teste, como, espera=8):
    o = setup(teste.lower())
    client(o, "C3", "filmeA")             # C3 -> O4 -> (O2 ou O3) -> S1
    time.sleep(7)
    relay = origem(o, "O4", "S1/filmeA")
    print(f"     O4 recebe o filmeA via {relay}; a provocar a falha de {relay} ({como})")
    if como == "kill":
        o.kill(relay)
    elif como == "sair":
        o.kill(relay, graceful=True)
    else:
        o.freeze(relay)
    time.sleep(espera)
    novo = origem(o, "O4", "S1/filmeA")
    s = o.last_stats("C3")
    return o, relay, novo, s


def t3_falha_relay():
    print("T3: falha abrupta (kill -9) de um nó intermédio")
    o, relay, novo, s = _falha_de_relay("T3", "kill")
    check("T3", healthy(o, "C3") and novo not in (relay, None),
          f"O4 passou a receber via {novo}; C3 continua a ver (maior falha {s['maior_falha']})")
    o.stop_all()


def t4_saida_ordeira():
    print("T4: saída ordeira (ADEUS) de um nó intermédio")
    o, relay, novo, s = _falha_de_relay("T4", "sair")
    check("T4", healthy(o, "C3") and novo not in (relay, None) and fnum(s["maior_falha"]) < 1000,
          f"O4 passou a receber via {novo}; maior falha no C3 {s['maior_falha']} (sem esperar timeout)")
    o.stop_all()


def t4b_falha_silenciosa():
    print(f"T4b: nó intermédio congelado (SIGSTOP) -> deteção pelo timeout (2 heartbeats + 1 s = {2 * HB + 1:.0f} s)")
    o, relay, novo, s = _falha_de_relay("T4b", "congelar", espera=2 * HB + 6)
    check("T4b", healthy(o, "C3") and novo not in (relay, None),
          f"O4 passou a receber via {novo}; maior falha no C3 {s['maior_falha']}")
    o.stop_all()


def t5_onode_do_cliente():
    print("T5: o onode do cliente morre (o cliente fica sem vídeo) e volta (o vídeo volta)")
    o = setup("t5")
    client(o, "C2", "filmeA")             # C2 -> O3
    time.sleep(7)
    antes = healthy(o, "C2")
    o.kill("O3")
    time.sleep(5)
    s = o.last_stats("C2")
    sem_video = fnum(s["fps"]) == 0 and "não responde" in o.log("C2")
    o.start("O3", "onode.py")
    time.sleep(9)
    check("T5", antes and sem_video, f"O3 morreu: C2 ficou sem vídeo (fps={s['fps']}) e avisa que o onode não responde")
    nviz = len(re.findall(r"Vizinho \w+ .* ligado", o.log("O3")))
    check("T5", healthy(o, "C2"), f"O3 voltou (religou-se a {nviz} vizinhos): C2 volta a ver "
                                  f"(fps={o.last_stats('C2')['fps']})")
    o.stop_all()


def t6_metrica_atraso():
    print("T6: métrica com atraso (40 ms numa ligação do O4, alterado em execução)")
    o = setup("t6")
    client(o, "C3", "filmeA")             # O4 chega ao S1 por O2 ou O3 (custo 2 cada)
    time.sleep(7)
    a = origem(o, "O4", "S1/filmeA")
    b = "O3" if a == "O2" else "O2"

    def delay(x, ms):                     # atraso nos dois sentidos da ligação O4-x
        o.ottctl("O4", f"delay {o.ip[x]} {ms}")
        o.ottctl(x, f"delay {o.ip['O4']} {ms}")

    delay(a, 40)
    time.sleep(HB + 6)                    # uma medição de RTT (uma por heartbeat)
    p1 = origem(o, "O4", "S1/filmeA")
    check("T6", p1 == b and healthy(o, "C3"),
          f"ligação O4-{a} passa a 40 ms (custo 1 + 2×8): O4 troca a Origem {a} -> {p1}")
    with open(os.path.join(OUT, "t6", "vizinhos_O4.txt"), "w") as f:
        f.write(o.ottctl("O4", "vizinhos"))
    delay(a, 0)
    delay(b, 40)
    time.sleep(2 * HB + 8)                # 2 medições: o RTT de O4-a tem de voltar a 0
    p2 = origem(o, "O4", "S1/filmeA")
    check("T6", p2 == a and healthy(o, "C3"), f"o atraso passa para O4-{b}: O4 volta à Origem {p2}")
    o.stop_all()


def t7_escolha_servidor():
    print("T7: filmeB está nos dois servidores: escolha do melhor e falha de servidor")
    o = setup("t7")
    client(o, "C2", "filmeB")             # O3 está a 1 salto do S1 e a 2 do S2
    client(o, "C4", "filmeB")             # O5 está a 1 salto do S2 e a 2 do S1
    time.sleep(8)
    a, b = o.last_stats("C2"), o.last_stats("C4")
    sa, sb = nome_servidor(o, a["fonte"]), nome_servidor(o, b["fonte"])
    check("T7", sa == "S1" and sb == "S2",
          f"cada onode escolhe o melhor servidor: C2 (via O3) <- {sa}, C4 (via O5) <- {sb}")
    o.kill("S1")
    time.sleep(9)
    a = o.last_stats("C2")
    check("T7", nome_servidor(o, a["fonte"]) == "S2" and healthy(o, "C2"),
          f"S1 caiu: C2 passou para {nome_servidor(o, a['fonte'])} (trocas={a['trocas']}, "
          f"maior falha {a['maior_falha']})")
    o.stop_all()


def t8_poda():
    print("T8: sem clientes não há tráfego (poda)")
    o = setup("t8")
    client(o, "C3", "filmeA")
    time.sleep(7)
    on = linha_rota(o, "S1", "S1/filmeA")
    o.cmd("C3", "stop")
    time.sleep(3)
    off = linha_rota(o, "S1", "S1/filmeA")
    check("T8", " ativa" in on, f"com cliente: {on.strip()}")
    check("T8", "inativa" in off, f"sem cliente: {off.strip()}")
    poda = sum(o.log(n).count("poda") for n in ("O1", "O2", "O3", "O4", "O5", "S1"))
    check("T8", poda > 0, f"{poda} mensagens de poda registadas ao longo do ramo")
    o.stop_all()


def t9_metrica_perdas():
    print("T9: métrica com perdas (30% numa ligação, medidas com o próprio vídeo)")
    o = setup("t9")
    client(o, "C3", "filmeA")
    time.sleep(7)
    a = origem(o, "O4", "S1/filmeA")
    o.ottctl(a, f"perda {o.ip['O4']} 30")  # o relay descarta 30% do vídeo que envia ao O4
    time.sleep(8)                         # uma janela de perdas (5 s) + margem
    p1 = origem(o, "O4", "S1/filmeA")
    linha = next((l for l in o.ottctl("O4", "vizinhos").splitlines() if l.startswith(a + " ")), "")
    check("T9", p1 not in (a, None) and healthy(o, "C3", min_fps=12),
          f"perdas em {a}->O4: O4 troca a Origem {a} -> {p1}; ligação vista pelo O4: {' '.join(linha.split()[3:])}")
    # hold-down: sem vídeo pela ligação má, a perda fica congelada; o O4 não volta a experimentá-la logo
    trocas = o.log("O4").count("Árvore S1: pai")
    time.sleep(20)
    novas = o.log("O4").count("Árvore S1: pai") - trocas
    check("T9", novas == 0 and origem(o, "O4", "S1/filmeA") == p1,
          f"hold-down: em 20 s o O4 não volta a {a} ({novas} trocas de Origem)")
    o.stop_all()


def t12_silencio_sem_fluxo():
    print("T12: numa ligação sem fluxo só passam os heartbeats (nada de vídeo, ATIVAR ou PING)")
    import json
    o = setup("t12")
    client(o, "C3", "filmeA")             # O4 recebe por O2; a ligação O1-O3 não leva fluxo
    time.sleep(8)

    def contadores():
        a = json.loads(o.ottctl("O1", "estado"))["controlo_enviado"]["O3"]
        b = json.loads(o.ottctl("O3", "estado"))["controlo_enviado"]["O1"]
        return a["msgs"] + b["msgs"], a["video"] + b["video"]
    m0, v0 = contadores()
    time.sleep(30)
    m1, v1 = contadores()
    esperado = 30 / HB * (4 + 2 * 2)      # ALIVE+RESP nos 2 sentidos + anúncio de 2 servidores nos 2 sentidos
    check("T12", v1 - v0 == 0, f"ligação O1-O3 sem fluxo: {v1 - v0} pacotes de vídeo em 30 s")
    check("T12", m1 - m0 <= esperado + 2,
          f"ligação O1-O3 sem fluxo: {m1 - m0} mensagens de controlo em 30 s (máximo previsto {esperado:.0f})")
    o.stop_all()


def t10_route_poisoning():
    print("T10: route poisoning + condição de viabilidade (sem caminho completo nos anúncios)")
    o = setup("t10")
    client(o, "C4", "filmeA")             # C4 -> O5; o O5 chega ao S1 por O2 (custo 2)
    time.sleep(7)
    via = origem(o, "O5", "S1/filmeA")
    o.kill(via)
    time.sleep(6)                         # sem PEDIDO_SEQ teria de esperar pelo próximo heartbeat
    s = o.last_stats("C4")
    log_o5 = o.log("O5")
    envenenou = "custo infinito" in log_o5 or "deixou de chegar" in log_o5
    nova = origem(o, "O5", "S1/filmeA")
    check("T10", healthy(o, "C4") and nova not in (via, None) and fnum(s["maior_falha"]) < 2000,
          f"{via} morreu: o O5 recusou a rota velha (não viável), anunciou custo infinito={envenenou}, "
          f"pediu um anúncio novo ao servidor e passou a receber via {nova}; maior falha no C4 {s['maior_falha']}")
    o.stop_all()


def t11_volta_a_melhor_rota():
    print("T11: a melhor rota morre (troca para outra) e volta (regressa à melhor)")
    o = setup("t11")
    client(o, "C3", "filmeA")             # O4 -> O2 -> S1 (melhor); alternativa O3
    time.sleep(7)
    melhor = origem(o, "O4", "S1/filmeA")
    o.kill(melhor)
    time.sleep(6)
    alternativa = origem(o, "O4", "S1/filmeA")
    check("T11", alternativa not in (melhor, None) and healthy(o, "C3"),
          f"{melhor} morreu: O4 passou para a alternativa {alternativa}")
    o.start(melhor, "onode.py")
    time.sleep(10)
    de_volta = origem(o, "O4", "S1/filmeA")
    s = o.last_stats("C3")
    check("T11", de_volta == melhor and healthy(o, "C3"),
          f"{melhor} voltou: O4 regressou à melhor Origem {de_volta} (maior falha no C3 {s['maior_falha']})")
    o.stop_all()


def t13_falha_catastrofica():
    print("T13: falha catastrófica (morrem os dois caminhos do O4 para o S1) e regresso")
    o = setup("t13")
    client(o, "C3", "filmeA")             # O4 recebe do S1 pelo O2 (alternativa O3)
    client(o, "C4", "filmeA")             # O5 também
    time.sleep(8)
    o.kill("O2")
    time.sleep(4)
    log_o4 = o.log("O4")
    check("T13", "ENDANGERED" in log_o4 and "Reserva: se O3 cair, ligo-me a S1" in log_o4,
          "O2 morreu: o O4 ficou só com o O3, pediu-lhe o próximo salto (ENDANGERED) e guardou o S1 como reserva")
    o.kill("O3")
    time.sleep(7)
    s = o.last_stats("C3")
    check("T13", "a abrir ligação de recurso" in o.log("O4") and origem(o, "O4", "S1/filmeA") == "S1"
          and healthy(o, "C3") and healthy(o, "C4"),
          f"O3 também morreu: o O4 abriu uma ligação de recurso ao S1 e os clientes do O4 e do O5 voltaram a ver "
          f"(maior falha no C3 {s['maior_falha']})")
    o.start("O2", "onode.py")
    o.start("O3", "onode.py")
    time.sleep(12)
    check("T13", origem(o, "O4", "S1/filmeA") == "O2" and "já não é precisa" in o.log("O4")
          and healthy(o, "C3") and healthy(o, "C4"),
          "O2 e O3 voltaram: a árvore volta à original (O4 pelo O2) e a ligação de recurso fecha")
    o.stop_all()


def t14_volta_so_um():
    print("T14: depois da falha catastrófica volta só o O2; o O2 volta a morrer -> o O4 reabre o recurso")
    o = setup("t14")
    client(o, "C3", "filmeA")
    client(o, "C4", "filmeA")
    time.sleep(8)
    o.kill("O2")
    time.sleep(4)
    o.kill("O3")
    time.sleep(7)
    o.start("O2", "onode.py")             # o O3 continua em baixo
    time.sleep(12)
    check("T14", origem(o, "O4", "S1/filmeA") == "O2" and "já não é precisa" in o.log("O4")
          and healthy(o, "C3"),
          "só o O2 voltou: o O4 regressa ao O2 e fecha o recurso (O5 e S2 também passam pelo O2)")
    o.kill("O2")
    time.sleep(8)
    s = o.last_stats("C3")
    check("T14", o.log("O4").count("a abrir ligação de recurso") == 2 and origem(o, "O4", "S1/filmeA") == "S1"
          and healthy(o, "C3"),
          f"o O2 voltou a morrer com o O3 em baixo: o O4 usou a reserva guardada e reabriu o recurso ao S1 "
          f"(maior falha no C3 {s['maior_falha']})")
    o.stop_all()


def main():
    os.makedirs(OUT, exist_ok=True)
    tests = [t1_basico, t2_arvore, t3_falha_relay, t4_saida_ordeira, t4b_falha_silenciosa,
             t5_onode_do_cliente, t6_metrica_atraso, t7_escolha_servidor, t8_poda,
             t9_metrica_perdas, t10_route_poisoning, t11_volta_a_melhor_rota, t12_silencio_sem_fluxo,
             t13_falha_catastrofica, t14_volta_so_um]
    only = os.environ.get("ONLY")
    for t in tests:
        if only and not t.__name__.startswith(only):
            continue
        try:
            t()
        except Exception as e:
            check(t.__name__, False, f"exceção: {e!r}")
        for o in TODOS:                   # garante que não ficam processos pendurados
            o.stop_all()
    if not only:                          # só o T13 e o T14 devem abrir ligações de recurso
        import glob
        n = sum(open(f, errors="replace").read().count("a abrir ligação de recurso")
                for f in glob.glob(os.path.join(OUT, "*", "*.log")) if os.sep + "t13" + os.sep not in f and os.sep + "t14" + os.sep not in f)
        check("Reparação", n == 0, f"fora do T13 e do T14, nenhuma ligação de recurso aberta na Topologia 3 ({n})")
    ok = sum(1 for r in results if r[1])
    print(f"\n{ok}/{len(results)} verificações passaram")
    with open(os.path.join(OUT, "resultados.md"), "w") as f:
        f.write("| Teste | Resultado | Descrição |\n|---|---|---|\n")
        for t, r, d in results:
            f.write(f"| {t} | {'PASS' if r else 'FAIL'} | {d} |\n")
    sys.exit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    main()
