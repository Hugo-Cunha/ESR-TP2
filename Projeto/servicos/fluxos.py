# Serviços de FLUXOS: ativação e poda dos ramos da árvore.
#
# Um fluxo é o par (servidor, stream). Quando um cliente pede uma stream ao seu onode:
#   - o onode escolhe o melhor servidor que a tem e envia ATIVAR à Origem para ele;
#   - esse nó regista quem pediu como Destino e, se ainda não recebia o fluxo,
#     envia ATIVAR à sua própria Origem... até chegar ao servidor.
# Assim liga-se um ramo à árvore. Onde dois ramos se juntam passa só uma cópia.
#
# Quando um nó fica sem Destinos (e sem clientes), envia DESATIVAR à Origem
# (poda). Os ATIVAR são repetidos a cada HEARTBEAT, só nas ligações por onde passa
# o fluxo; um Destino que deixe de os enviar é removido ao fim de 2 heartbeats + 1 s
# (assim nada fica pendurado se um nó morrer).

import time

from comum import config
from comum.log import log
from comum.mensagem import Mensagem
from servicos import vizinhos


##################################################################################
#* Receção de ATIVAR / DESATIVAR

def handle_ativar(db, ip, msg):
    servidor, stream = msg.dados["servidor"], msg.dados["stream"]
    if servidor == db.meu_ip and stream not in db.streams_locais:
        return                                # pediram-nos uma stream que não temos
    fluxo = db.obter_fluxo(servidor, stream)
    if ip not in fluxo.destinos:
        log(f"{db.nome_fluxo(fluxo)}: novo filho {db.nome_de(ip)}")
    fluxo.destinos[ip] = time.time()
    atualizar(db)


def handle_desativar(db, ip, msg):
    fluxo = db.fluxos.get((msg.dados["servidor"], msg.dados["stream"]))
    if fluxo and fluxo.destinos.pop(ip, None) is not None:
        log(f"{db.nome_fluxo(fluxo)}: o filho {db.nome_de(ip)} saiu (poda)")
        atualizar(db)


##################################################################################
#* Acertar os pedidos com as rotas atuais

def atualizar(db, so_urgente=True):
    """Chamada sempre que algo muda (rota, destino, vizinho). Para cada fluxo:
       - se é preciso e ainda não o pedimos à Origem atual -> ATIVAR (e DESATIVAR à antiga);
       - se já não é preciso -> DESATIVAR (poda) e esquecê-lo.
    so_urgente (por omissão): só se troca de pai se o atual já não serve (caiu ou
    deixou de chegar ao servidor). A troca entre dois pais que funcionam só é feita
    pelo ciclo de 1 s (svc_manter_rotas, so_urgente=False), para que as oscilações de
    menos de 1 s, enquanto chegam anúncios e medições, não gerem ATIVAR/DESATIVAR."""
    escolher_servidores(db)
    for chave in list(db.fluxos):
        fluxo = db.fluxos[chave]
        if fluxo.servidor == db.meu_ip:       # sou o servidor deste fluxo: não peço a ninguém
            if not fluxo.preciso():
                log(f"{db.nome_fluxo(fluxo)}: INATIVO (sem filhos): deixo de enviar")
                del db.fluxos[chave]
            continue

        rota = db.rotas.get(fluxo.servidor)
        origem = rota.origem if rota else None
        if fluxo.preciso() and fluxo.pedido_a != origem:
            if so_urgente and _pai_serve(db, fluxo, rota):
                continue
            nome = db.nome_fluxo(fluxo)
            if fluxo.pedido_a:
                _enviar(db, fluxo.pedido_a, Mensagem.DESATIVAR, fluxo)
            antigo = fluxo.pedido_a or getattr(fluxo, "pai_que_caiu", None)
            fluxo.pai_que_caiu = None
            if origem and antigo:
                log(f"{nome}: troca de pai {db.nome_de(antigo)} -> {db.nome_de(origem)}")
            elif origem:
                log(f"{nome}: ATIVO, pedido ao pai {db.nome_de(origem)}")
            else:
                log(f"{nome}: sem pai (não há caminho para o servidor)")
            if origem:
                _enviar(db, origem, Mensagem.ATIVAR, fluxo)
            fluxo.pedido_a = origem
        elif not fluxo.preciso():
            if fluxo.pedido_a:
                _enviar(db, fluxo.pedido_a, Mensagem.DESATIVAR, fluxo)
                log(f"{db.nome_fluxo(fluxo)}: INATIVO (sem filhos): poda enviada ao pai {db.nome_de(fluxo.pedido_a)}")
            del db.fluxos[chave]


def _pai_serve(db, fluxo, rota):
    """O pai atual ainda está ligado e ainda chega ao servidor?"""
    v = db.vizinhos.get(fluxo.pedido_a) if fluxo.pedido_a else None
    return v is not None and v.ligado() and rota is not None and fluxo.pedido_a in rota.candidatos


def _enviar(db, ip, tipo, fluxo):
    vizinhos.enviar(db, ip, Mensagem(tipo, dados={"servidor": fluxo.servidor, "stream": fluxo.stream}))
    if tipo == Mensagem.ATIVAR:
        fluxo.ultimo_ativar = time.time()


def esquecer_vizinho(db, ip):
    """Um vizinho caiu: deixa de ser destino e deixa de ser a quem pedimos fluxos."""
    for fluxo in db.fluxos.values():
        fluxo.destinos.pop(ip, None)
        if fluxo.pedido_a == ip:
            fluxo.pedido_a = None
            fluxo.pai_que_caiu = ip           # só para o log dizer "troca de pai X -> Y"


##################################################################################
#* Serviço de manutenção (de 1 em 1 s)

def svc_manter_fluxos(db):
    while db.a_correr:
        time.sleep(1)
        with db.lock:
            agora = time.time()
            for fluxo in list(db.fluxos.values()):
                # destinos que deixaram de refrescar o pedido
                for ip, instante in list(fluxo.destinos.items()):
                    if agora - instante > config.DESTINO_TIMEOUT:
                        del fluxo.destinos[ip]
                        log(f"{db.nome_fluxo(fluxo)}: o filho {db.nome_de(ip)} deixou de pedir (expirou)")
                # refrescar o nosso pedido (soft state)
                if fluxo.pedido_a and agora - fluxo.ultimo_ativar >= config.ATIVAR_INTERVALO:
                    _enviar(db, fluxo.pedido_a, Mensagem.ATIVAR, fluxo)
            atualizar(db)


##################################################################################
#* Clientes ligados a este onode: para cada um, escolher o servidor da stream

def escolher_servidores(db):
    """Atribui cada cliente ao fluxo (melhor servidor, stream). Se o servidor que
    usava deixar de estar alcançável (ou aparecer um melhor), muda sozinho."""
    for fluxo in db.fluxos.values():
        fluxo.clientes = set()
    for ip, cliente in db.clientes.items():
        servidor = melhor_servidor(db, cliente["stream"])
        if servidor != cliente.get("servidor"):
            nome = db.nome_de(servidor) if servidor else "nenhum"
            if servidor in db.rotas:
                nome = db.rotas[servidor].nome_servidor
            log(f"Cliente {ip}: '{cliente['stream']}' vem do servidor {nome}")
            cliente["servidor"] = servidor
        if servidor:
            db.obter_fluxo(servidor, cliente["stream"]).clientes.add(ip)


def carga(db, ip_vizinho, servidor):
    """Nº de fluxos ativos de OUTROS servidores que recebemos deste vizinho."""
    return sum(1 for f in db.fluxos.values()
               if f.pedido_a == ip_vizinho and f.servidor != servidor and f.preciso())


def melhor_servidor(db, stream):
    """Servidor com a stream e menor custo (se este nó for um servidor que a tem, é ele)."""
    if stream in db.streams_locais:
        return db.meu_ip
    opcoes = [(rota.custo, rota.saltos, rota.servidor) for rota in db.rotas.values()
              if rota.origem and stream in rota.streams]
    return min(opcoes)[2] if opcoes else None
