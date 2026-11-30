"""Calculos, parser XML do DiskSPD e geracao de relatorios do Modulo 2 (Disco).

Somente stdlib (sem dependencias Windows) para rodar em testes unitarios na CI
Linux. A orquestracao de processo, arquivo temporario, SMART e overlay fica em
Testes/2_disco/2_teste_disco.py.
"""

import json
import os
import statistics
import xml.etree.ElementTree as ET

# =============================================================================
# PERFIS PADRAO CRYSTALDISKMARK
# =============================================================================
PERFIS = (
    {
        "id": "SEQ1M_Q8T1",
        "rotulo": "SEQ1M Q8T1",
        "bloco": "1M",
        "fila": 8,
        "threads": 1,
        "aleatorio": False,
    },
    {
        "id": "SEQ1M_Q1T1",
        "rotulo": "SEQ1M Q1T1",
        "bloco": "1M",
        "fila": 1,
        "threads": 1,
        "aleatorio": False,
    },
    {
        "id": "RND4K_Q32T1",
        "rotulo": "RND4K Q32T1",
        "bloco": "4K",
        "fila": 32,
        "threads": 1,
        "aleatorio": True,
    },
    {
        "id": "RND4K_Q1T1",
        "rotulo": "RND4K Q1T1",
        "bloco": "4K",
        "fila": 1,
        "threads": 1,
        "aleatorio": True,
    },
)

OPERACOES = ("Leitura", "Escrita")

PERFIL_LEGADO_ID = "SEQ1M_Q1T1"

PADROES = {
    "Drive": "C:\\",
    "TamanhoArquivoGB": 8,
    "Repeticoes": 5,
    "DuracaoSeg": 10,
    "WarmupSeg": 5,
    "PausaRepeticaoSeg": 5,
    "CooldownBlocoSeg": 60,
    "ModoCache": "Su",
    "BufferAleatorio": "16M",
    "MargemLivreGB": 2,
}

MODOS_CACHE_VALIDOS = ("Su", "Sh", "Sb", "S", "Sw", "Suw", "Swu", "Sm")

BYTES_POR_MIB = 1024 * 1024
BYTES_POR_GIB = 1024 * 1024 * 1024


# =============================================================================
# CONFIGURACAO
# =============================================================================
def _ler_bloco_disco(caminho):
    try:
        with open(caminho, encoding="utf-8-sig") as f:
            dados = json.load(f)
        bloco = dados.get("Disco") if isinstance(dados, dict) else None
        return bloco if isinstance(bloco, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _aplicar_bloco(cfg, bloco):
    for chave, padrao in PADROES.items():
        if chave not in bloco or bloco[chave] is None:
            continue
        try:
            if isinstance(padrao, int):
                cfg[chave] = int(bloco[chave])
            elif isinstance(padrao, float):
                cfg[chave] = float(bloco[chave])
            else:
                cfg[chave] = str(bloco[chave]).strip()
        except (TypeError, ValueError):
            pass


def carregar_config(raiz_hub, ambiente=None):
    """Carrega bloco 'Disco' de config.json + override opcional em config.local.json.

    Variaveis de ambiente HUB_DISCO_* permitem overrides pontuais (ex.: testes
    rapidos de fumaca) sem editar arquivos versionados.
    """
    ambiente = os.environ if ambiente is None else ambiente
    cfg = dict(PADROES)
    if raiz_hub:
        _aplicar_bloco(cfg, _ler_bloco_disco(os.path.join(raiz_hub, "config.json")))
        _aplicar_bloco(cfg, _ler_bloco_disco(os.path.join(raiz_hub, "config.local.json")))

    env_ints = {
        "HUB_DISCO_REPETICOES": "Repeticoes",
        "HUB_DISCO_DURACAO_S": "DuracaoSeg",
        "HUB_DISCO_WARMUP_S": "WarmupSeg",
        "HUB_DISCO_PAUSA_S": "PausaRepeticaoSeg",
        "HUB_DISCO_COOLDOWN_S": "CooldownBlocoSeg",
        "HUB_DISCO_TAMANHO_GB": "TamanhoArquivoGB",
        "HUB_DISCO_MARGEM_GB": "MargemLivreGB",
    }
    for env_k, cfg_k in env_ints.items():
        val = str(ambiente.get(env_k, "")).strip()
        if val.isdigit():
            cfg[cfg_k] = int(val)

    env_drive = str(ambiente.get("HUB_DISCO_DRIVE", "")).strip()
    if env_drive:
        cfg["Drive"] = env_drive

    # Override opcional em MiB para smoke tests rapidos (mantem TamanhoArquivoGB no CSV)
    env_mb = str(ambiente.get("HUB_DISCO_TAMANHO_MB", "")).strip()
    if env_mb.isdigit() and int(env_mb) >= 16:
        cfg["TamanhoArquivoMB"] = int(env_mb)
    else:
        cfg["TamanhoArquivoMB"] = max(1, cfg["TamanhoArquivoGB"]) * 1024

    cfg["Drive"] = normalizar_drive(cfg["Drive"])
    cfg["TamanhoArquivoGB"] = max(1, int(cfg["TamanhoArquivoGB"]))
    cfg["Repeticoes"] = max(1, int(cfg["Repeticoes"]))
    cfg["DuracaoSeg"] = max(1, int(cfg["DuracaoSeg"]))
    cfg["WarmupSeg"] = max(0, int(cfg["WarmupSeg"]))
    cfg["PausaRepeticaoSeg"] = max(0, int(cfg["PausaRepeticaoSeg"]))
    cfg["CooldownBlocoSeg"] = max(0, int(cfg["CooldownBlocoSeg"]))
    cfg["MargemLivreGB"] = max(0, int(cfg["MargemLivreGB"]))
    if cfg["ModoCache"] not in MODOS_CACHE_VALIDOS:
        cfg["ModoCache"] = PADROES["ModoCache"]
    return cfg


def normalizar_drive(drive):
    """Normaliza 'C', 'C:', 'C:\\' -> 'C:\\' (mantem caminhos absolutos como estao)."""
    texto = str(drive or PADROES["Drive"]).strip()
    if not texto:
        return PADROES["Drive"]
    if len(texto) == 1 and texto.isalpha():
        return f"{texto.upper()}:\\"
    if len(texto) == 2 and texto[0].isalpha() and texto[1] == ":":
        return f"{texto[0].upper()}:\\"
    if len(texto) == 3 and texto[0].isalpha() and texto[1] == ":" and texto[2] in ("\\", "/"):
        return f"{texto[0].upper()}:\\"
    return texto


def letra_drive(drive):
    """Extrai a letra da unidade ('C:\\' -> 'C'), ou None se nao for drive Windows."""
    norm = normalizar_drive(drive)
    if len(norm) >= 2 and norm[0].isalpha() and norm[1] == ":":
        return norm[0].upper()
    return None


def plano_execucao(perfis=PERFIS, operacoes=OPERACOES):
    """Ordem CrystalDiskMark: todas as leituras dos perfis, depois todas as escritas."""
    plano = []
    idx = 0
    for operacao in operacoes:
        for perfil in perfis:
            idx += 1
            plano.append({
                "bloco_num": idx,
                "perfil": perfil,
                "operacao": operacao,
            })
    return plano


def montar_comando_diskspd(caminho_diskspd, arquivo_teste, perfil, operacao, cfg):
    """Monta lista de argumentos para execucao segura do diskspd.exe (shell=False)."""
    if operacao not in OPERACOES:
        raise ValueError(f"Operacao invalida: {operacao}")
    cmd = [
        str(caminho_diskspd),
        f"-b{perfil['bloco']}",
        f"-d{int(cfg['DuracaoSeg'])}",
        f"-o{int(perfil['fila'])}",
        f"-t{int(perfil['threads'])}",
        f"-W{int(cfg['WarmupSeg'])}",
        f"-{cfg['ModoCache']}",
        "-L",
        "-Rxml",
        "-z",
    ]
    if perfil.get("aleatorio"):
        cmd.append("-r")
    if operacao == "Leitura":
        cmd.append("-w0")
    else:
        cmd.append("-w100")
        buf = str(cfg.get("BufferAleatorio") or "").strip()
        if buf:
            cmd.append(f"-Z{buf}")
    cmd.append(str(arquivo_teste))
    return cmd


# =============================================================================
# PARSER XML DO DISKSPD
# =============================================================================
def extrair_xml_diskspd(saida_texto):
    """Isola o bloco <Results>...</Results>, ignorando linhas WARNING: antes do XML."""
    texto = saida_texto or ""
    inicio = texto.find("<Results")
    fim = texto.rfind("</Results>")
    if inicio < 0 or fim < 0 or fim < inicio:
        raise ValueError("Saida do DiskSPD nao contem bloco XML <Results>...</Results>.")
    return texto[inicio : fim + len("</Results>")]


def _float_tag(elem, tag):
    if elem is None:
        return None
    node = elem.find(tag)
    if node is None or not (node.text or "").strip():
        return None
    try:
        return float(node.text.strip())
    except ValueError:
        return None


def _int_tag(elem, tag):
    if elem is None:
        return None
    node = elem.find(tag)
    if node is None or not (node.text or "").strip():
        return None
    try:
        return int(node.text.strip())
    except ValueError:
        return None


def _ler_percentil_ms(lat_elem, alvo, tag_especifica):
    """Busca o valor em ms de um percentil exato (95, 99, 100) nos <Bucket> do XML."""
    if lat_elem is None:
        return None
    for bucket in lat_elem.findall("Bucket"):
        pct = _float_tag(bucket, "Percentile")
        if pct is None:
            continue
        if abs(pct - alvo) < 1e-6:
            val = _float_tag(bucket, tag_especifica)
            if val is None:
                val = _float_tag(bucket, "TotalMilliseconds")
            return val
    return None


def parse_diskspd_xml(saida_texto, operacao):
    """Extrai MB/s (MiB/s), IOPS e latencias (us) do XML gerado pelo diskspd -L -Rxml."""
    if operacao not in OPERACOES:
        raise ValueError(f"Operacao invalida: {operacao}")

    xml_str = extrair_xml_diskspd(saida_texto)
    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError as exc:
        raise ValueError(f"XML invalido do DiskSPD: {exc}") from exc

    timespan = root.find("TimeSpan")
    if timespan is None:
        raise ValueError("Bloco <TimeSpan> ausente no XML do DiskSPD.")

    tempo_s = _float_tag(timespan, "TestTimeSeconds")
    if tempo_s is None or tempo_s <= 0:
        raise ValueError("TestTimeSeconds invalido ou ausente no XML do DiskSPD.")

    is_read = operacao == "Leitura"
    bytes_tag = "ReadBytes" if is_read else "WriteBytes"
    count_tag = "ReadCount" if is_read else "WriteCount"
    avg_lat_tag = "AverageReadMilliseconds" if is_read else "AverageWriteMilliseconds"
    bucket_lat_tag = "ReadMilliseconds" if is_read else "WriteMilliseconds"

    total_bytes = 0
    total_ios = 0
    targets_encontrados = 0
    for thread in timespan.findall("Thread"):
        for target in thread.findall("Target"):
            targets_encontrados += 1
            b = _int_tag(target, bytes_tag)
            if b is None:
                b = _int_tag(target, "BytesCount") or 0
            c = _int_tag(target, count_tag)
            if c is None:
                c = _int_tag(target, "IOCount") or 0
            total_bytes += b
            total_ios += c

    if targets_encontrados == 0:
        raise ValueError("Nenhum <Thread>/<Target> encontrado no XML do DiskSPD.")

    mbps = (total_bytes / BYTES_POR_MIB) / tempo_s
    iops = total_ios / tempo_s

    lat_elem = timespan.find("Latency")
    lat_media_ms = _float_tag(lat_elem, avg_lat_tag)
    if lat_media_ms is None:
        lat_media_ms = _float_tag(lat_elem, "AverageTotalMilliseconds")
    lat_p95_ms = _ler_percentil_ms(lat_elem, 95.0, bucket_lat_tag)
    lat_p99_ms = _ler_percentil_ms(lat_elem, 99.0, bucket_lat_tag)
    lat_max_ms = _ler_percentil_ms(lat_elem, 100.0, bucket_lat_tag)

    return {
        "mbps": mbps,
        "iops": iops,
        "lat_media_us": lat_media_ms * 1000.0 if lat_media_ms is not None else None,
        "lat_p95_us": lat_p95_ms * 1000.0 if lat_p95_ms is not None else None,
        "lat_p99_us": lat_p99_ms * 1000.0 if lat_p99_ms is not None else None,
        "lat_max_us": lat_max_ms * 1000.0 if lat_max_ms is not None else None,
        "tempo_s": tempo_s,
        "bytes": total_bytes,
        "io_count": total_ios,
    }


# =============================================================================
# PARSER SMART / TEMPERATURA
# =============================================================================
def _num_ou_none(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return val
    s = str(val).strip()
    if not s:
        return None
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return None


def _str_ou_none(val):
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def parse_smart_json(texto):
    """Interpreta JSON retornado pela consulta PowerShell de disco/SMART (best-effort)."""
    vazio = {
        "modelo": None,
        "barramento": None,
        "tipo_midia": None,
        "temperatura_c": None,
        "desgaste_pct": None,
        "horas_ligado": None,
        "erros_leitura": None,
        "erros_escrita": None,
    }
    if not (texto or "").strip():
        return vazio
    try:
        raw = json.loads(texto.strip())
    except ValueError:
        return vazio
    if isinstance(raw, list):
        raw = raw[0] if raw else {}
    if not isinstance(raw, dict):
        return vazio

    modelo = _str_ou_none(raw.get("Model")) or _str_ou_none(raw.get("FriendlyName"))
    temp = _num_ou_none(raw.get("Temp"))
    # Controladores sem sensor retornam 0 ou valores absurdos; descarta <= 0 ou > 150
    if temp is not None and (temp <= 0 or temp > 150):
        temp = None

    return {
        "modelo": modelo,
        "barramento": _str_ou_none(raw.get("BusType")),
        "tipo_midia": _str_ou_none(raw.get("MediaType")),
        "temperatura_c": int(round(temp)) if temp is not None else None,
        "desgaste_pct": _num_ou_none(raw.get("Wear")),
        "horas_ligado": _num_ou_none(raw.get("PowerOnHours")),
        "erros_leitura": _num_ou_none(raw.get("ReadErrors")),
        "erros_escrita": _num_ou_none(raw.get("WriteErrors")),
    }


def consolidar_smart(inicial, amostras_temp, final):
    """Consolida leituras SMART inicial, intermediarias e final num resumo unico."""
    ini = inicial or {}
    fim = final or {}
    temps = []
    for t in [ini.get("temperatura_c"), *(amostras_temp or []), fim.get("temperatura_c")]:
        if t is not None:
            temps.append(t)

    def _pick(chave):
        return fim.get(chave) if fim.get(chave) is not None else ini.get(chave)

    return {
        "modelo": _pick("modelo"),
        "barramento": _pick("barramento"),
        "tipo_midia": _pick("tipo_midia"),
        "temp_inicial": ini.get("temperatura_c"),
        "temp_pico": max(temps) if temps else None,
        "temp_final": fim.get("temperatura_c") if fim.get("temperatura_c") is not None else (temps[-1] if temps else None),
        "desgaste_pct": _pick("desgaste_pct"),
        "horas_ligado": _pick("horas_ligado"),
        "erros_leitura": _pick("erros_leitura"),
        "erros_escrita": _pick("erros_escrita"),
    }


# =============================================================================
# ESTATISTICA E FORMATACAO
# =============================================================================
def estatisticas_serie(valores):
    """Retorna mediana, media, min, max e CV% (desvio amostral) de uma serie numerica."""
    vals = [float(v) for v in valores if v is not None]
    if not vals:
        return {
            "n": 0,
            "mediana": None,
            "media": None,
            "min": None,
            "max": None,
            "cv": None,
        }
    media = statistics.mean(vals)
    mediana = statistics.median(vals)
    cv = None
    if len(vals) >= 2 and media > 0:
        cv = (statistics.stdev(vals) / media) * 100.0
    elif len(vals) >= 2:
        cv = 0.0
    return {
        "n": len(vals),
        "mediana": mediana,
        "media": media,
        "min": min(vals),
        "max": max(vals),
        "cv": cv,
    }


def resumir_bloco(amostras):
    """Agrega as N repeticoes de um bloco (perfil x operacao)."""
    st_mbps = estatisticas_serie([a.get("mbps") for a in amostras])
    st_iops = estatisticas_serie([a.get("iops") for a in amostras])
    st_lat_med = estatisticas_serie([a.get("lat_media_us") for a in amostras])
    st_lat_p95 = estatisticas_serie([a.get("lat_p95_us") for a in amostras])
    st_lat_p99 = estatisticas_serie([a.get("lat_p99_us") for a in amostras])
    st_lat_max = estatisticas_serie([a.get("lat_max_us") for a in amostras])
    return {
        "n": st_mbps["n"],
        "mbps_mediana": st_mbps["mediana"],
        "mbps_media": st_mbps["media"],
        "mbps_min": st_mbps["min"],
        "mbps_max": st_mbps["max"],
        "mbps_cv": st_mbps["cv"],
        "iops_mediana": st_iops["mediana"],
        "iops_media": st_iops["media"],
        "iops_max": st_iops["max"],
        "lat_media_us": st_lat_med["mediana"],
        "lat_p95_us": st_lat_p95["mediana"],
        "lat_p99_us": st_lat_p99["mediana"],
        "lat_max_us": st_lat_max["max"],
    }


def resumir_todos_blocos(amostras):
    """Agrupa lista de amostras em dict[(perfil_id, operacao)] -> resumo."""
    grupos = {}
    for a in amostras:
        chave = (a["perfil_id"], a["operacao"])
        grupos.setdefault(chave, []).append(a)
    return {chave: resumir_bloco(itens) for chave, itens in grupos.items()}


def formatar_ptbr(valor, casas=2, vazio="N/A"):
    if valor is None:
        return vazio
    return f"{float(valor):.{casas}f}".replace(".", ",")


def _fmt_csv_num(valor, casas=2):
    if valor is None:
        return "N/A"
    return f"{float(valor):.{casas}f}"


def _fmt_csv_int(valor):
    if valor is None:
        return "N/A"
    return str(int(round(float(valor))))


# =============================================================================
# GERACAO DE CSVs E TABELA RESUMO
# =============================================================================
CABECALHO_DETALHADO = [
    "Bloco",
    "Perfil",
    "Operacao",
    "Repeticao",
    "MBps",
    "IOPS",
    "Lat_Media_us",
    "Lat_P95_us",
    "Lat_P99_us",
    "Lat_Max_us",
    "Temp_C",
]


def linhas_detalhado_csv(amostras):
    """Linhas PT-BR (separador ';', decimal ',') para resultado_validacao_disco_*.csv."""
    linhas = []
    for a in amostras:
        linhas.append([
            a.get("bloco_num", ""),
            a.get("perfil_id", ""),
            a.get("operacao", ""),
            a.get("repeticao", ""),
            formatar_ptbr(a.get("mbps"), 2),
            formatar_ptbr(a.get("iops"), 2),
            formatar_ptbr(a.get("lat_media_us"), 1),
            formatar_ptbr(a.get("lat_p95_us"), 1),
            formatar_ptbr(a.get("lat_p99_us"), 1),
            formatar_ptbr(a.get("lat_max_us"), 1),
            _fmt_csv_int(a.get("temp_c")),
        ])
    return linhas


def linhas_disco_csv(resumos, cfg, smart_info=None, perfis=PERFIS):
    """Linhas [Metrica, Valor, Unidade] para o CSV tematico disco.csv do Hub."""
    smart = smart_info or {}
    linhas = []

    # 1. Aliases legados (retrocompatibilidade com planilhas/relatorios antigos -> SEQ1M_Q1T1)
    leg_r = resumos.get((PERFIL_LEGADO_ID, "Leitura"), {})
    leg_w = resumos.get((PERFIL_LEGADO_ID, "Escrita"), {})
    baterias_leg = leg_r.get("n") or leg_w.get("n") or 0
    linhas.extend([
        ["Baterias_Executadas", str(baterias_leg), "un"],
        ["Leitura_Media", _fmt_csv_num(leg_r.get("mbps_media"), 2), "MB/s"],
        ["Escrita_Media", _fmt_csv_num(leg_w.get("mbps_media"), 2), "MB/s"],
        ["Leitura_Maxima", _fmt_csv_num(leg_r.get("mbps_max"), 2), "MB/s"],
        ["Leitura_Minima", _fmt_csv_num(leg_r.get("mbps_min"), 2), "MB/s"],
        ["Escrita_Maxima", _fmt_csv_num(leg_w.get("mbps_max"), 2), "MB/s"],
        ["Escrita_Minima", _fmt_csv_num(leg_w.get("mbps_min"), 2), "MB/s"],
        ["Drive_Testado", cfg.get("Drive", PADROES["Drive"]), ""],
    ])

    # 2. Metadados da execucao
    tamanho_mb = cfg.get("TamanhoArquivoMB", cfg.get("TamanhoArquivoGB", PADROES["TamanhoArquivoGB"]) * 1024)
    linhas.extend([
        ["Disco_Modelo", smart.get("modelo") or "N/A", ""],
        ["Disco_Barramento", smart.get("barramento") or "N/A", ""],
        ["Disco_Tipo_Midia", smart.get("tipo_midia") or "N/A", ""],
        ["Arquivo_Teste_MB", str(int(tamanho_mb)), "MB"],
        ["Repeticoes_Por_Perfil", str(int(cfg.get("Repeticoes", PADROES["Repeticoes"]))), "un"],
        ["Duracao_Medicao", str(int(cfg.get("DuracaoSeg", PADROES["DuracaoSeg"]))), "s"],
        ["Warmup", str(int(cfg.get("WarmupSeg", PADROES["WarmupSeg"]))), "s"],
        ["Modo_Cache", str(cfg.get("ModoCache", PADROES["ModoCache"])), ""],
    ])

    # 3. Metricas completas por perfil x operacao
    for perfil in perfis:
        pid = perfil["id"]
        for operacao in OPERACOES:
            res = resumos.get((pid, operacao), {})
            pref = f"{pid}_{operacao}"
            linhas.extend([
                [f"{pref}_Mediana", _fmt_csv_num(res.get("mbps_mediana"), 2), "MB/s"],
                [f"{pref}_Media", _fmt_csv_num(res.get("mbps_media"), 2), "MB/s"],
                [f"{pref}_Minima", _fmt_csv_num(res.get("mbps_min"), 2), "MB/s"],
                [f"{pref}_Maxima", _fmt_csv_num(res.get("mbps_max"), 2), "MB/s"],
                [f"{pref}_CV", _fmt_csv_num(res.get("mbps_cv"), 2), "%"],
                [f"{pref}_IOPS_Mediana", _fmt_csv_num(res.get("iops_mediana"), 1), "IOPS"],
                [f"{pref}_IOPS_Maxima", _fmt_csv_num(res.get("iops_max"), 1), "IOPS"],
                [f"{pref}_Latencia_Media", _fmt_csv_num(res.get("lat_media_us"), 1), "us"],
                [f"{pref}_Latencia_P95", _fmt_csv_num(res.get("lat_p95_us"), 1), "us"],
                [f"{pref}_Latencia_P99", _fmt_csv_num(res.get("lat_p99_us"), 1), "us"],
                [f"{pref}_Latencia_Max", _fmt_csv_num(res.get("lat_max_us"), 1), "us"],
            ])

    # 4. SMART / Temperatura
    linhas.extend([
        ["Temp_Inicial", _fmt_csv_int(smart.get("temp_inicial")), "C"],
        ["Temp_Pico", _fmt_csv_int(smart.get("temp_pico")), "C"],
        ["Temp_Final", _fmt_csv_int(smart.get("temp_final")), "C"],
        ["SMART_Desgaste", _fmt_csv_int(smart.get("desgaste_pct")), "%"],
        ["SMART_Horas_Ligado", _fmt_csv_int(smart.get("horas_ligado")), "h"],
        ["SMART_Erros_Leitura", _fmt_csv_int(smart.get("erros_leitura")), "un"],
        ["SMART_Erros_Escrita", _fmt_csv_int(smart.get("erros_escrita")), "un"],
    ])
    return linhas


def _celula_mbps(res):
    if not res or res.get("mbps_mediana") is None:
        return "N/A"
    med = formatar_ptbr(res["mbps_mediana"], 1)
    mx = formatar_ptbr(res["mbps_max"], 1)
    cv = f"{formatar_ptbr(res['mbps_cv'], 1)}%" if res.get("mbps_cv") is not None else "-"
    return f"{med} ({mx} | {cv})"


def _celula_par_int(val_r, val_w):
    sr = f"{int(round(val_r))}" if val_r is not None else "N/A"
    sw = f"{int(round(val_w))}" if val_w is not None else "N/A"
    return f"{sr:>7} / {sw:<7}"


def formatar_tabela_cdm(resumos, smart_info=None, perfis=PERFIS):
    """Tabela resumo estilo CrystalDiskMark (destaque: Mediana, com Max e CV% ao lado)."""
    smart = smart_info or {}
    linhas = [
        "=== RESUMO DO BENCHMARK DE SSD (Padrao CrystalDiskMark - Destaque: Mediana) ===",
        f"{'Perfil':<12} | {'Leitura MB/s (Max | CV%)':<26} | {'Escrita MB/s (Max | CV%)':<26} | {'IOPS R / W':<17} | {'Lat p99 R / W (us)':<18}",
        "-" * 111,
    ]
    for perfil in perfis:
        pid = perfil["id"]
        r = resumos.get((pid, "Leitura"), {})
        w = resumos.get((pid, "Escrita"), {})
        col_r = _celula_mbps(r)
        col_w = _celula_mbps(w)
        col_iops = _celula_par_int(r.get("iops_mediana"), w.get("iops_mediana"))
        col_lat = _celula_par_int(r.get("lat_p99_us"), w.get("lat_p99_us"))
        linhas.append(f"{perfil['rotulo']:<12} | {col_r:<26} | {col_w:<26} | {col_iops:<17} | {col_lat:<18}")

    linhas.append("-" * 111)
    t_ini = f"{smart['temp_inicial']} C" if smart.get("temp_inicial") is not None else "N/A"
    t_pico = f"{smart['temp_pico']} C" if smart.get("temp_pico") is not None else "N/A"
    t_fim = f"{smart['temp_final']} C" if smart.get("temp_final") is not None else "N/A"
    desg = f"{int(round(smart['desgaste_pct']))}%" if smart.get("desgaste_pct") is not None else "N/A"
    modelo = smart.get("modelo") or "N/A"
    barr = smart.get("barramento") or "N/A"
    linhas.append(f"Disco        | {modelo} ({barr})")
    linhas.append(f"SMART / Temp | Inicial: {t_ini} | Pico: {t_pico} | Final: {t_fim} | Desgaste: {desg}")
    return "\n".join(linhas)
