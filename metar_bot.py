#!/usr/bin/env python3
"""
metar_bot.py — Bot de METAR/TAF para Telegram, região de Curitiba
Autor: gerado com Claude

Dependências:
    pip install requests

Uso:
    python3 metar_bot.py --taf       # TAF decodificado (rodar às 07:00)
    python3 metar_bot.py --checar    # Analisa METARs e alerta se necessário

Crontab sugerido:
    0 7 * * *    python3 ~/metar_bot.py --taf
    0 7-17 * * * python3 ~/metar_bot.py --checar
    30 17 * * *  python3 ~/metar_bot.py --checar
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import dotenv
import requests

# ─────────────────────────────────────────────────────────────────────────────
# CONFIG — edite aqui
# ─────────────────────────────────────────────────────────────────────────────
dotenv.load_dotenv()
CONFIG = {
    "telegram_token": os.getenv("telegram_token"),
    "telegram_chat_id": os.getenv("telegram_chat_id"),  # seu chat_id pessoal
    # Aeroporto principal (referência de pressão e teto)
    "icao_principal": "SBCT",
    # Rede de sentinelas — ordem importa para inferência de direção
    # (direção aproximada em relação a Curitiba)
    "sentinelas": {
        "SBCT": "local (SJP)",
        "SBJV": "SE — Joinville",
        "SBLO": "N — Londrina",
        "SBCA": "W - Cascavel",
        "SBMG": "W — Maringá",
        "SBFL": "SE — Florianópolis",
        "SBNF": "SE — Navegantes",
    },
    # Horas de histórico para buscar (5-6 METARs ~ 3h com emissão horária)
    "horas_historico": 3,
    # Limiares de alerta
    "pressao_queda_2leituras": 2.0,  # hPa — queda entre 2 METARs consecutivos
    "pressao_queda_3h": 4.0,  # hPa — queda total em 3h
    "teto_alerta_ft": 3000,  # ft — teto abaixo disso e abaixando = alerta
    "vento_rajada_kt": 20,  # kt — rajada acima disso = alerta
    "visib_alerta_m": 1500,  # m  — visibilidade abaixo disso = alerta
    "variacao_direcao_graus": 60,  # ° — mudança brusca de direção = alerta
    # Arquivo de estado (evita spam de alertas repetidos)
    "estado_arquivo": "/tmp/metar_bot_estado.json",
}

# Fenômenos que sempre disparam alerta imediato
FENOMENOS_CRITICOS = {"TS", "TSRA", "TSGR", "TSGS", "VCTS", "CB", "TCU"}
FENOMENOS_CHUVA = {"RA", "SHRA", "TSRA", "DZ", "FZRA", "GR"}
FENOMENOS_VISIB = {"FG", "BR", "MIFG", "BCFG"}


# ─────────────────────────────────────────────────────────────────────────────
# TELEGRAM
# ─────────────────────────────────────────────────────────────────────────────
def telegram_send(texto: str):
    url = f"https://api.telegram.org/bot{CONFIG['telegram_token']}/sendMessage"
    payload = {
        "chat_id": CONFIG["telegram_chat_id"],
        "text": texto,
        "parse_mode": "HTML",
    }
    try:
        r = requests.post(url, json=payload, timeout=10)
        r.raise_for_status()
    except Exception as e:
        print(f"[ERRO Telegram] {e}", file=sys.stderr)


# ─────────────────────────────────────────────────────────────────────────────
# AVIATIONWEATHER API
# ─────────────────────────────────────────────────────────────────────────────
BASE_URL = "https://aviationweather.gov/api/data"


def buscar_metars(icao: str, horas: int = 3) -> list[dict]:
    """Retorna lista de METARs decodificados (mais recente primeiro)."""
    try:
        r = requests.get(
            f"{BASE_URL}/metar",
            params={"ids": icao, "hours": horas, "format": "json"},
            timeout=10,
        )
        r.raise_for_status()
        dados = r.json()
        return dados if isinstance(dados, list) else []
    except Exception as e:
        print(f"[ERRO METAR {icao}] {e}", file=sys.stderr)
        return []


def buscar_taf(icao: str) -> dict | None:
    """Retorna TAF decodificado (primeiro resultado)."""
    try:
        r = requests.get(
            f"{BASE_URL}/taf",
            params={"ids": icao, "format": "json"},
            timeout=10,
        )
        r.raise_for_status()
        dados = r.json()
        return dados[0] if isinstance(dados, list) and dados else None
    except Exception as e:
        print(f"[ERRO TAF {icao}] {e}", file=sys.stderr)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS DE DECODIFICAÇÃO
# ─────────────────────────────────────────────────────────────────────────────
def cobertura_label(cov: str) -> str:
    return {
        "FEW": "poucas",
        "SCT": "esparsas",
        "BKN": "quebrado",
        "OVC": "encoberto",
    }.get(cov, cov)


def teto_de_metar(metar: dict) -> int | None:
    """Retorna altitude do teto (BKN ou OVC) em ft, ou None."""
    clouds = metar.get("clouds", [])
    for c in clouds:
        cov = c.get("cover", "")
        alt = c.get("base")  # já vem em ft
        if cov in ("BKN", "OVC") and alt is not None:
            return int(alt)
    return None


def fenomenos_de_metar(metar: dict) -> set[str]:
    """Extrai conjunto de códigos de fenômenos do METAR."""
    wxs = metar.get("wxString", "") or ""
    tokens = set()
    for token in wxs.split():
        # Remove intensidade (+/-) e descritores simples
        token = token.lstrip("+-").replace("MI", "").replace("BC", "").replace("DR", "")
        tokens.add(token)
    return tokens


def vento_dir(metar: dict) -> int | None:
    d = metar.get("wdir")
    if d == "VRB" or d is None:
        return None
    try:
        return int(d)
    except (ValueError, TypeError):
        return None


def diff_direcao(a: int, b: int) -> int:
    """Diferença angular entre duas direções (0-180)."""
    d = abs(a - b) % 360
    return min(d, 360 - d)


def hora_metar(metar: dict) -> str:
    """Retorna hora UTC formatada."""
    obs = metar.get("obsTime", "")
    if obs:
        try:
            dt = datetime.fromtimestamp(obs, tz=timezone(timedelta(hours=-3)))
            return dt.strftime("%H:%M UTC")
        except Exception:
            pass
    return "??:??"


def nuvens_texto(metar: dict) -> str:
    clouds = metar.get("clouds", [])
    if not clouds:
        return "céu limpo"
    partes = []
    for c in clouds:
        cov = c.get("cover", "")
        alt = c.get("base")
        tipo = c.get("type", "")
        sufixo = f" ({tipo})" if tipo in ("CB", "TCU") else ""
        if alt:
            partes.append(f"{cobertura_label(cov)}{sufixo} {alt}ft")
        else:
            partes.append(cobertura_label(cov) + sufixo)
    return ", ".join(partes)


def visib_texto(metar: dict) -> str:
    v = metar.get("visib")
    if v is None:
        return "?"
    try:
        vm = float(v)
        if vm >= 9999:
            return ">10km"
        elif vm >= 1000:
            return f"{int(vm / 1000 * 10) / 10:.1f}km"
        else:
            return f"{int(vm)}m"
    except (ValueError, TypeError):
        return str(v)


def wx_texto(fenomenos: set) -> str:
    mapa = {
        "RA": "chuva",
        "SHRA": "pancadas de chuva",
        "TSRA": "trovoada c/ chuva",
        "TS": "trovoada",
        "VCTS": "trovoada na vizinhança",
        "DZ": "garoa",
        "FG": "nevoeiro",
        "BR": "neblina",
        "MIFG": "nevoeiro raso",
        "BCFG": "nevoeiro em bancos",
        "GR": "granizo",
        "FZRA": "chuva engelante",
        "CB": "Cb presente",
        "TCU": "TCu presente",
        "TSGR": "trovoada c/ granizo",
    }
    labels = [mapa.get(f, f) for f in fenomenos if f]
    return ", ".join(labels) if labels else "sem fenômenos"


# ─────────────────────────────────────────────────────────────────────────────
# ESTADO (anti-spam)
# ─────────────────────────────────────────────────────────────────────────────
def carregar_estado() -> dict:
    try:
        with open(CONFIG["estado_arquivo"]) as f:
            return json.load(f)
    except Exception:
        return {}


def salvar_estado(estado: dict):
    try:
        with open(CONFIG["estado_arquivo"], "w") as f:
            json.dump(estado, f)
    except Exception as e:
        print(f"[ERRO estado] {e}", file=sys.stderr)


def alerta_ja_enviado(estado: dict, chave: str, janela_min: int = 90) -> bool:
    """Retorna True se o alerta com essa chave foi enviado há menos de janela_min minutos."""
    ts = estado.get(chave)
    if not ts:
        return False
    try:
        ultimo = datetime.fromisoformat(ts)
        return (datetime.now(timezone.utc) - ultimo) < timedelta(minutes=janela_min)
    except Exception:
        return False


def marcar_alerta(estado: dict, chave: str):
    estado[chave] = datetime.now(timezone.utc).isoformat()


# ─────────────────────────────────────────────────────────────────────────────
# ANÁLISE DE TENDÊNCIA (METARs históricos)
# ─────────────────────────────────────────────────────────────────────────────
def analisar_tendencia(metars: list[dict]) -> list[str]:
    """
    Recebe lista de METARs do mais recente ao mais antigo.
    Retorna lista de alertas gerados (strings).
    """
    if len(metars) < 2:
        return []

    alertas = []
    mais_recente = metars[0]
    mais_antigo = metars[-1]

    # — Pressão —
    qnh_serie = []
    for m in reversed(metars):  # cronológico
        q = m.get("altim")
        if q:
            try:
                qnh_serie.append(float(q))
            except (ValueError, TypeError):
                pass

    if len(qnh_serie) >= 2:
        queda_total = qnh_serie[0] - qnh_serie[-1]
        queda_consec = qnh_serie[-2] - qnh_serie[-1]

        if queda_consec >= CONFIG["pressao_queda_2leituras"]:
            alertas.append(
                f"📉 Pressão caindo: {qnh_serie[-2]:.0f}→{qnh_serie[-1]:.0f} hPa "
                f"({queda_consec:+.1f} hPa na última leitura)"
            )
        if len(qnh_serie) >= 3 and queda_total >= CONFIG["pressao_queda_3h"]:
            alertas.append(
                f"📉📉 Queda rápida de pressão: {qnh_serie[0]:.0f}→{qnh_serie[-1]:.0f} hPa "
                f"em ~{CONFIG['horas_historico']}h — frente se aproximando"
            )

    # — Teto abaixando —
    teto_atual = teto_de_metar(mais_recente)
    teto_antigo = teto_de_metar(mais_antigo)
    if (
        teto_atual is not None
        and teto_antigo is not None
        and teto_atual < teto_antigo
        and teto_atual < CONFIG["teto_alerta_ft"]
    ):
        alertas.append(
            f"☁️ Teto abaixando: {teto_antigo}ft → {teto_atual}ft "
            f"(abaixo de {CONFIG['teto_alerta_ft']}ft)"
        )

    # — Fenômenos críticos no METAR mais recente —
    wx_atual = fenomenos_de_metar(mais_recente)
    criticos = wx_atual & FENOMENOS_CRITICOS
    if criticos:
        for f in criticos:
            alertas.append(f"⛈️ {wx_texto({f})} reportado em SBCT")

    # — Chuva presente —
    chuva = wx_atual & FENOMENOS_CHUVA
    if chuva:
        alertas.append(f"🌧️ Precipitação em SBCT: {wx_texto(chuva)}")

    # — Visibilidade baixa —
    visib = mais_recente.get("visib")
    if visib:
        try:
            if float(visib) < CONFIG["visib_alerta_m"]:
                alertas.append(
                    f"🌫️ Visibilidade baixa em SBCT: {visib_texto(mais_recente)}"
                )
        except (ValueError, TypeError):
            pass

    # — Rajada de vento —
    wgst = mais_recente.get("wgst")
    if wgst:
        try:
            if int(wgst) >= CONFIG["vento_rajada_kt"]:
                wspd = mais_recente.get("wspd", "?")
                alertas.append(f"💨 Rajada em SBCT: {wspd}kt com rajadas de {wgst}kt")
        except (ValueError, TypeError):
            pass

    # — Mudança brusca de direção de vento —
    dirs = []
    for m in metars:
        d = vento_dir(m)
        if d is not None:
            dirs.append(d)
    if (
        len(dirs) >= 2
        and diff_direcao(dirs[0], dirs[-1]) >= CONFIG["variacao_direcao_graus"]
    ):
        alertas.append(
            f"🔄 Mudança de direção do vento: {dirs[-1]}°→{dirs[0]}° "
            f"(±{diff_direcao(dirs[0], dirs[-1])}°) — possível passagem de frente"
        )

    return alertas


# ─────────────────────────────────────────────────────────────────────────────
# ANÁLISE DAS SENTINELAS
# ─────────────────────────────────────────────────────────────────────────────
def analisar_sentinelas() -> list[str]:
    """
    Verifica o METAR mais recente de cada sentinela.
    Retorna alertas com indicação de direção.
    """
    alertas = []
    for icao, direcao in CONFIG["sentinelas"].items():
        metars = buscar_metars(icao, horas=1)
        if not metars:
            continue
        m = metars[0]
        wx = fenomenos_de_metar(m)
        criticos = wx & FENOMENOS_CRITICOS
        clouds = m.get("clouds", [])
        cb_tcu = any(c.get("type") in ("CB", "TCU") for c in clouds)

        if criticos or cb_tcu:
            fenoms = wx_texto(criticos) if criticos else ""
            cb_str = "CB/TCU detectado" if cb_tcu else ""
            partes = [p for p in [fenoms, cb_str] if p]
            alertas.append(
                f"🔭 <b>{icao}</b> ({direcao}): {', '.join(partes)} — "
                f"tempo ruim pode estar se deslocando em direção a Curitiba"
            )

    return alertas


# ─────────────────────────────────────────────────────────────────────────────
# FORMATAÇÃO DO TAF
# ─────────────────────────────────────────────────────────────────────────────
def periodo_taf(inicio, fim) -> str:
    """Formata período de validade de um grupo TAF.
    Aceita tanto Unix timestamp (int/float) quanto string ISO."""

    def parse_tempo(v):
        if v is None:
            return None
        try:
            # Unix timestamp
            return datetime.fromtimestamp(int(v), tz=timezone.utc)
        except (ValueError, TypeError):
            pass
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except Exception:
            return None

    t_ini = parse_tempo(inicio)
    t_fim = parse_tempo(fim)
    if t_ini and t_fim:
        return f"{t_ini.strftime('%Hh')}–{t_fim.strftime('%Hh')} UTC"
    return f"{inicio}–{fim}"


def formatar_taf(taf: dict) -> str:
    linhas = []
    icao = taf.get("icaoId", "SBCT")
    raw = taf.get("rawTAF", "")

    linhas.append(f"📋 <b>TAF {icao}</b> — previsão do dia\n")

    forecast = taf.get("fcsts", [])
    if not forecast:
        linhas.append(f"<code>{raw}</code>")
        return "\n".join(linhas)

    for grupo in forecast:
        tipo = grupo.get("fcstChange", "BASE")
        ini = grupo.get("timeFrom")
        fim = grupo.get("timeTo")
        prob = grupo.get("probability")

        # Monta cabeçalho do grupo
        if tipo == "TEMPO":
            header = f"⏱ <b>TEMPO</b> {periodo_taf(ini, fim)}"
        elif tipo == "BECMG":
            header = f"↗️ <b>BECMG</b> {periodo_taf(ini, fim)}"
        elif prob:
            header = f"🎲 <b>PROB{prob}</b> {periodo_taf(ini, fim)}"
        else:
            header = f"🕐 <b>Base</b> {periodo_taf(ini, fim)}"

        # Condições — só exibe campos presentes (None = herda do grupo anterior)
        linhas_grupo = [header]

        wdir = grupo.get("wdir")
        wspd = grupo.get("wspd")
        wgst = grupo.get("wgst")
        if wdir is not None and wspd is not None:
            if str(wdir).upper() == "VRB":
                vento_str = f"variável/{wspd}kt"
            else:
                vento_str = f"{wdir}°/{wspd}kt"
            if wgst:
                vento_str += f" (raj. {wgst}kt)"
            linhas_grupo.append(f"  💨 Vento: {vento_str}")

        visib_v = grupo.get("visib")
        if visib_v is not None:
            try:
                vm = float(visib_v)
                if vm >= 9999:
                    visib_fmt = ">10km"
                elif vm >= 1000:
                    visib_fmt = f"{vm / 1000:.1f}km"
                else:
                    visib_fmt = f"{int(vm)}m"
            except (ValueError, TypeError):
                visib_fmt = str(visib_v)
            linhas_grupo.append(f"  👁 Visib: {visib_fmt}")

        clouds_v = grupo.get("clouds")
        if clouds_v:
            linhas_grupo.append(f"  ☁️ Nuvens: {nuvens_texto({'clouds': clouds_v})}")

        wx_v = grupo.get("wxString")
        if wx_v:
            wx_set = set(wx_v.split())
            linhas_grupo.append(f"  🌦 Tempo: {wx_texto(wx_set)}")
        elif wx_v == "":
            linhas_grupo.append("  🌦 Tempo: sem fenômenos")
        # wx_v is None = campo ausente nesse grupo, omite silenciosamente

        linhas.append("\n".join(linhas_grupo))

    # Alerta se houver condições críticas no TAF
    alertas_taf = []
    for grupo in forecast:
        wx_set = set((grupo.get("wxString") or "").split())
        criticos = wx_set & FENOMENOS_CRITICOS
        if criticos:
            ini = grupo.get("timeFrom", "")
            alertas_taf.append(
                f"{wx_texto(criticos)} às {periodo_taf(ini, grupo.get('timeTo', ''))}"
            )

    if alertas_taf:
        linhas.append(f"\n⚠️ <b>Atenção:</b> {'; '.join(alertas_taf)}")

    linhas.append("\n🏍️ <i>Verifique antes de sair!</i>")
    return "\n\n".join(linhas)


# ─────────────────────────────────────────────────────────────────────────────
# MODO --taf
# ─────────────────────────────────────────────────────────────────────────────
def cmd_taf():
    icao = CONFIG["icao_principal"]
    taf = buscar_taf(icao)
    if not taf:
        print(f"[TAF] Sem dados para {icao}.")
        return
    msg = formatar_taf(taf)
    telegram_send(msg)
    print("[TAF] Mensagem enviada.")


# ─────────────────────────────────────────────────────────────────────────────
# MODO --checar
# ─────────────────────────────────────────────────────────────────────────────
def cmd_checar():
    estado = carregar_estado()
    alertas_finais = []

    # 1) Análise de tendência no aeroporto principal
    metars = buscar_metars(CONFIG["icao_principal"], horas=CONFIG["horas_historico"])
    if metars:
        tendencias = analisar_tendencia(metars)
        for alerta in tendencias:
            chave = f"sbct_{alerta[:40]}"
            if not alerta_ja_enviado(estado, chave):
                alertas_finais.append(alerta)
                marcar_alerta(estado, chave)

        # Linha de status resumida (só aparece se houver alertas)
        if alertas_finais:
            m = metars[0]
            qnh = m.get("altim", "?")
            wx = fenomenos_de_metar(m)
            status = (
                f"📍 <b>SBCT agora</b> — {hora_metar(m)}\n"
                f"  QNH {qnh} hPa | Vento {m.get('wdir', '?')}°/{m.get('wspd', '?')}kt"
                f"{' raj.' + str(m.get('wgst')) + 'kt' if m.get('wgst') else ''}\n"
                f"  Visib {visib_texto(m)} | {nuvens_texto(m)}\n"
                f"  {wx_texto(wx) if wx else 'sem fenômenos'}"
            )
            alertas_finais.insert(0, status)

    # 2) Sentinelas
    alertas_sentinelas = analisar_sentinelas()
    for alerta in alertas_sentinelas:
        chave = f"sentinela_{alerta[:40]}"
        if not alerta_ja_enviado(estado, chave):
            alertas_finais.append(alerta)
            marcar_alerta(estado, chave)

    salvar_estado(estado)

    if alertas_finais:
        msg = "⚠️ <b>Alerta meteorológico — região de Curitiba</b>\n\n"
        msg += "\n\n".join(alertas_finais)
        telegram_send(msg)
        print(f"[CHECAR] {len(alertas_finais)} alerta(s) enviado(s).")
    else:
        print("[CHECAR] Sem alertas. Bot silencioso.")


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Bot METAR/TAF Telegram — Curitiba")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--taf", action="store_true", help="Envia TAF decodificado do dia"
    )
    group.add_argument(
        "--checar", action="store_true", help="Analisa METARs e alerta se necessário"
    )
    args = parser.parse_args()

    if CONFIG["telegram_token"] == "SEU_TOKEN_AQUI":
        print(
            "⚠️  Configure telegram_token e telegram_chat_id no CONFIG antes de usar!",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.taf:
        cmd_taf()
    elif args.checar:
        cmd_checar()


if __name__ == "__main__":
    cmd_checar()
