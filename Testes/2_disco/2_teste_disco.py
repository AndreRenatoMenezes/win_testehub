"""Benchmark completo de SSD no padrao CrystalDiskMark (Modulo 2 — Disco).

Executa 4 perfis de I/O (SEQ1M Q8T1, SEQ1M Q1T1, RND4K Q32T1 e RND4K Q1T1) em
leitura e escrita usando o Microsoft DiskSPD v2.2.0 (mesmo motor do
CrystalDiskMark 8/9), coletando MB/s, IOPS, latencia (media, p95, p99 e max) e
telemetria SMART/temperatura (best-effort via Storage CIM do Windows).

Parametros configuraveis no bloco "Disco" do config.json (com override opcional
em config.local.json ou variaveis de ambiente HUB_DISCO_*).
Calculos puros e parsers ficam em Testes/_lib/disco_calc.py.
"""

import csv
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime

DIRETORIO_ATUAL = os.path.dirname(os.path.abspath(__file__))
RAIZ_HUB = os.path.abspath(os.path.join(DIRETORIO_ATUAL, "..", ".."))
sys.path.insert(0, os.path.join(DIRETORIO_ATUAL, "..", "_lib"))

import disco_calc as dc  # noqa: E402

try:  # protocolo do monitor ao vivo do hub (Spec 004)
    from hub_progress import emit_alert, emit_progress, is_live_monitor_active  # noqa: E402
except ImportError:  # pragma: no cover - fora da arvore do hub
    def emit_progress(*_a, **_k):
        pass

    def emit_alert(*_a, **_k):
        pass

    def is_live_monitor_active():
        return False

try:
    from pynput import keyboard as kb
except ImportError:  # pragma: no cover - fallback sem pynput
    kb = None

# =============================================================================
# CONFIGURACAO E INTEGRACAO COM O HUB
# =============================================================================
CFG = dc.carregar_config(RAIZ_HUB)
SESSION_TIMESTAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
HUB_EVIDENCE_DIR = os.environ.get("HUB_EVIDENCE_DIR")
DIRETORIO_SAIDA = HUB_EVIDENCE_DIR if HUB_EVIDENCE_DIR else DIRETORIO_ATUAL
os.makedirs(DIRETORIO_SAIDA, exist_ok=True)

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# =============================================================================
# LOGGING
# =============================================================================
LOG_FILE = os.path.join(DIRETORIO_SAIDA, f"teste_disco_{SESSION_TIMESTAMP}.log")
logger = logging.getLogger("TesteDisco")
logger.setLevel(logging.INFO)
_fmt = logging.Formatter("[%(asctime)s] [%(levelname)-7s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
_fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
_fh.setFormatter(_fmt)
try:
    sys.stdout.reconfigure(errors="replace")  # caractere fora do cp1252 nao derruba o log
except (AttributeError, ValueError):
    pass
_ch = logging.StreamHandler(sys.stdout)
_ch.setFormatter(_fmt)
logger.addHandler(_fh)
logger.addHandler(_ch)

# =============================================================================
# PARADA SEGURA — Ctrl+Q + HUB_STOP_FILE
# =============================================================================
_stop_requested = threading.Event()
_ctrl_pressed = False
_proc_lock = threading.Lock()
_processo_atual = None
_exit_code = 0


def _sinalizar_parada_hub():
    caminho = os.environ.get("HUB_STOP_FILE")
    if caminho:
        try:
            with open(caminho, "w", encoding="utf-8") as f:
                f.write("ctrl+q")
        except OSError:
            pass


def _encerrar_processo_atual():
    with _proc_lock:
        proc = _processo_atual
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _on_key_press(key):
    global _ctrl_pressed
    if kb is None:
        return
    if key in (kb.Key.ctrl_l, kb.Key.ctrl_r):
        _ctrl_pressed = True
    if _ctrl_pressed and hasattr(key, "char") and key.char in ("q", "Q", "\x11"):
        logger.warning("Parada segura solicitada (Ctrl+Q).")
        _stop_requested.set()
        _sinalizar_parada_hub()
        _encerrar_processo_atual()


def _on_key_release(key):
    global _ctrl_pressed
    if kb is None:
        return
    if key in (kb.Key.ctrl_l, kb.Key.ctrl_r):
        _ctrl_pressed = False


def check_stop():
    stop_file = os.environ.get("HUB_STOP_FILE")
    if stop_file and os.path.exists(stop_file):
        _stop_requested.set()
    if _stop_requested.is_set():
        raise KeyboardInterrupt("Interrompido pelo usuario.")


def aguardar_com_parada(segundos, callback_tick=None):
    for restante in range(int(segundos), 0, -1):
        check_stop()
        if callback_tick is not None:
            callback_tick(restante)
        time.sleep(1)


# =============================================================================
# OVERLAY VISUAL (FEEDBACK FLUTUANTE CLICK-THROUGH — FALLBACK SEM LIVE MONITOR)
# =============================================================================
class MonitorOverlay:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Monitor de SSD")

        largura_tela = self.root.winfo_screenwidth()
        self.root.geometry(f"390x145+{largura_tela - 420}+30")
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#1e1e1e")

        self.root.update_idletasks()
        self._set_click_through()

        self.lbl_ciclo = tk.Label(
            self.root, text="Preparando...",
            fg="#00ff00", bg="#1e1e1e", font=("Segoe UI", 11, "bold")
        )
        self.lbl_ciclo.pack(pady=(10, 4))

        self.lbl_status = tk.Label(
            self.root, text="Iniciando benchmark de SSD...",
            fg="white", bg="#1e1e1e", font=("Segoe UI", 10)
        )
        self.lbl_status.pack(pady=0)

        self.lbl_tempo = tk.Label(
            self.root, text="Aguarde...",
            fg="#00d2ff", bg="#1e1e1e", font=("Consolas", 10)
        )
        self.lbl_tempo.pack(pady=4)

        self.lbl_hotkey = tk.Label(
            self.root, text="Ctrl+Q para parada segura",
            fg="#777777", bg="#1e1e1e", font=("Segoe UI", 8)
        )
        self.lbl_hotkey.pack(pady=(0, 6))

    def _set_click_through(self):
        try:
            import ctypes
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            LWA_ALPHA = 0x00000002

            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            style = style | WS_EX_LAYERED | WS_EX_TRANSPARENT
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            ctypes.windll.user32.SetLayeredWindowAttributes(hwnd, 0, 230, LWA_ALPHA)
        except Exception:
            pass

    def atualizar(self, titulo, status, tempo="--"):
        self.root.after(0, lambda: self.lbl_ciclo.config(text=titulo))
        self.root.after(0, lambda: self.lbl_status.config(text=status))
        if tempo != "--":
            self.root.after(0, lambda: self.lbl_tempo.config(text=f"Restante: {tempo}s"))
        else:
            self.root.after(0, lambda: self.lbl_tempo.config(text="Aguarde..."))

    def fechar(self):
        self.root.after(0, self.root.destroy)


# =============================================================================
# UTILITARIOS DE SISTEMA (SMART, ESPACO LIVRE, ARQUIVO DE TESTE, DISKSPD)
# =============================================================================
def resource_path(relative_path):
    """Caminho absoluto do recurso, tanto em dev quanto em bundle PyInstaller."""
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = DIRETORIO_ATUAL
    return os.path.join(base_path, relative_path)


def coletar_smart(drive):
    """Coleta modelo, barramento, temperatura e SMART via PowerShell (best-effort)."""
    letra = dc.letra_drive(drive)
    if os.name != "nt" or not letra:
        return dc.parse_smart_json("")

    ps_cmd = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"$part=Get-Partition -DriveLetter '{letra}';"
        "$disk=if($part){$part|Get-Disk}else{$null};"
        "$rel=if($disk){$disk|Get-StorageReliabilityCounter}else{$null};"
        "$pd=if($disk){Get-PhysicalDisk|Where-Object{$_.DeviceId -eq [string]$disk.Number}|Select-Object -First 1}else{$null};"
        "$model=if($disk){$disk.Model}else{$null};"
        "if(-not $model){$w=Get-CimInstance Win32_DiskDrive|Select-Object -First 1;if($w){$model=$w.Model}};"
        "[PSCustomObject]@{"
        "Model=$model;"
        "FriendlyName=if($disk){$disk.FriendlyName}else{$null};"
        "BusType=if($disk){[string]$disk.BusType}else{$null};"
        "MediaType=if($pd){[string]$pd.MediaType}else{$null};"
        "Temp=if($rel){$rel.Temperature}else{$null};"
        "Wear=if($rel){$rel.Wear}else{$null};"
        "PowerOnHours=if($rel){$rel.PowerOnHours}else{$null};"
        "ReadErrors=if($rel){$rel.ReadErrorsTotal}else{$null};"
        "WriteErrors=if($rel){$rel.WriteErrorsTotal}else{$null}"
        "}|ConvertTo-Json -Compress"
    )
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return dc.parse_smart_json(res.stdout)
    except Exception:
        pass
    return dc.parse_smart_json("")


def verificar_espaco_livre(drive, tamanho_mb, margem_gb):
    uso = shutil.disk_usage(drive)
    necessario = (tamanho_mb * dc.BYTES_POR_MIB) + (margem_gb * dc.BYTES_POR_GIB)
    livre_gb = uso.free / dc.BYTES_POR_GIB
    necessario_gb = necessario / dc.BYTES_POR_GIB
    if uso.free < necessario:
        raise RuntimeError(
            f"Espaco livre insuficiente em {drive}: {livre_gb:.2f} GB livres "
            f"(necessario pelo menos {necessario_gb:.2f} GB)."
        )
    return livre_gb


def preparar_arquivo_teste(caminho_arquivo, tamanho_mb, ui):
    """Cria o arquivo de teste uma unica vez com dados aleatorios incompressiveis."""
    chunk_mb = 4
    blocos_unicos = [os.urandom(chunk_mb * dc.BYTES_POR_MIB) for _ in range(4)]
    total_chunks = max(1, tamanho_mb // chunk_mb)
    resto_mb = tamanho_mb % chunk_mb

    logger.info(f"Preparando arquivo de teste ({tamanho_mb} MB) com dados aleatorios em: {caminho_arquivo}")
    ui.atualizar("Preparacao", f"Criando arquivo de {tamanho_mb} MB...", "--")
    emit_progress(
        "Preparacao",
        detalhe=f"Criando arquivo de {tamanho_mb} MB com dados aleatorios",
        aviso="Benchmark de SSD em andamento — nao execute tarefas pesadas",
    )

    t0 = time.perf_counter()
    with open(caminho_arquivo, "wb") as f:
        for idx in range(total_chunks):
            check_stop()
            f.write(blocos_unicos[idx % len(blocos_unicos)])
        if resto_mb > 0:
            check_stop()
            f.write(os.urandom(resto_mb * dc.BYTES_POR_MIB))
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    elapsed = time.perf_counter() - t0
    logger.info(f"Arquivo de teste preparado em {elapsed:.1f}s ({tamanho_mb / max(elapsed, 0.01):.1f} MB/s).")


def executar_diskspd(cmd, operacao, timeout_s):
    """Executa diskspd.exe sem shell e interpreta a saida XML."""
    global _processo_atual
    check_stop()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    with _proc_lock:
        _processo_atual = proc
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise RuntimeError(f"Timeout ({timeout_s}s) executando diskspd.exe.")
    finally:
        with _proc_lock:
            _processo_atual = None

    check_stop()
    if proc.returncode != 0:
        err_msg = (stderr or "").strip() or (stdout or "").strip()[:300]
        raise RuntimeError(f"diskspd retornou codigo {proc.returncode}: {err_msg}")
    return dc.parse_diskspd_xml(stdout, operacao)


def salvar_relatorios(pasta, amostras, resumos, smart_resumo, cfg):
    detalhado_path = os.path.join(pasta, f"resultado_validacao_disco_{SESSION_TIMESTAMP}.csv")
    with open(detalhado_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(dc.CABECALHO_DETALHADO)
        writer.writerows(dc.linhas_detalhado_csv(amostras))
    logger.info(f"Relatorio detalhado salvo em: {detalhado_path}")

    disco_csv_path = os.path.join(pasta, "disco.csv")
    with open(disco_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Metrica", "Valor", "Unidade"])
        writer.writerows(dc.linhas_disco_csv(resumos, cfg, smart_resumo))
    logger.info(f"CSV tematico gerado em: {disco_csv_path}")


def remover_arquivo_seguro(caminho):
    if caminho and os.path.exists(caminho):
        try:
            os.remove(caminho)
            logger.info(f"Arquivo temporario removido: {caminho}")
        except OSError as exc:
            logger.warning(f"Nao foi possivel remover arquivo temporario {caminho}: {exc}")


# =============================================================================
# FLUXO PRINCIPAL DO BENCHMARK
# =============================================================================
def iniciar_teste(ui):
    global _exit_code
    _exit_code = 0

    caminho_diskspd = resource_path("diskspd.exe")
    if not os.path.exists(caminho_diskspd):
        logger.error(f"Arquivo 'diskspd.exe' nao encontrado em: {caminho_diskspd}")
        emit_alert("diskspd.exe nao encontrado", "error")
        _exit_code = 1
        ui.fechar()
        return

    drive = CFG["Drive"]
    tamanho_mb = CFG["TamanhoArquivoMB"]
    repeticoes = CFG["Repeticoes"]
    duracao_s = CFG["DuracaoSeg"]
    warmup_s = CFG["WarmupSeg"]
    pausa_rep_s = CFG["PausaRepeticaoSeg"]
    cooldown_s = CFG["CooldownBlocoSeg"]
    margem_gb = CFG["MargemLivreGB"]

    plano = dc.plano_execucao()
    total_blocos = len(plano)
    total_passos = total_blocos * repeticoes
    timeout_exec = duracao_s + warmup_s + 90

    arquivo_teste = os.path.join(drive, "teste_automacao_disco.dat")
    arquivo_legado = os.path.join(drive, "teste_automacao_8gb.dat")

    logger.info("=== INICIANDO BENCHMARK COMPLETO DE SSD (PADRAO CRYSTALDISKMARK) ===")
    logger.info(
        f"Drive: {drive} | Arquivo: {tamanho_mb} MB | Perfis: {len(dc.PERFIS)} (R+W = {total_blocos} blocos) | "
        f"Repeticoes: {repeticoes} | Medicao: {duracao_s}s (+{warmup_s}s warmup) | "
        f"Pausa rep: {pausa_rep_s}s | Cooldown bloco: {cooldown_s}s | Cache: -{CFG['ModoCache']}"
    )
    if HUB_EVIDENCE_DIR:
        logger.info(f"Modo Hub ativo — evidencias em: {DIRETORIO_SAIDA}")

    amostras = []
    amostras_temp = []
    smart_inicial = None
    smart_final = None

    try:
        # Limpa eventual sobra de execucao anterior interrompida antes de checar espaco
        remover_arquivo_seguro(arquivo_teste)
        remover_arquivo_seguro(arquivo_legado)

        livre_gb = verificar_espaco_livre(drive, tamanho_mb, margem_gb)
        logger.info(f"Espaco livre verificado em {drive}: {livre_gb:.2f} GB disponiveis.")

        smart_inicial = coletar_smart(drive)
        logger.info(
            f"Disco detectado: {smart_inicial.get('modelo') or 'N/A'} "
            f"({smart_inicial.get('barramento') or 'N/A'} / {smart_inicial.get('tipo_midia') or 'N/A'}) | "
            f"Temp inicial: {smart_inicial.get('temperatura_c') if smart_inicial.get('temperatura_c') is not None else 'N/A'} C | "
            f"Desgaste: {smart_inicial.get('desgaste_pct') if smart_inicial.get('desgaste_pct') is not None else 'N/A'}%"
        )

        preparar_arquivo_teste(arquivo_teste, tamanho_mb, ui)

        passo_atual = 0
        for idx_bloco, item in enumerate(plano):
            bloco_num = item["bloco_num"]
            perfil = item["perfil"]
            operacao = item["operacao"]
            rotulo = perfil["rotulo"]

            logger.info(f"\n--- Bloco {bloco_num}/{total_blocos}: {rotulo} — {operacao} ({repeticoes}x) ---")
            amostras_bloco = []

            for rep in range(1, repeticoes + 1):
                check_stop()
                passo_atual += 1
                titulo = f"Bloco {bloco_num}/{total_blocos} — {rotulo} {operacao}"
                status = f"Repeticao {rep}/{repeticoes} ({duracao_s}s + {warmup_s}s warmup)"
                ui.atualizar(titulo, status, "--")
                emit_progress(
                    f"{rotulo} {operacao} ({rep}/{repeticoes})",
                    passo_atual,
                    total_passos,
                    f"Bloco {bloco_num}/{total_blocos} — DiskSPD -{CFG['ModoCache']}",
                    duracao_s=duracao_s + warmup_s,
                    aviso="Benchmark de SSD em andamento — nao execute tarefas pesadas",
                )

                cmd = dc.montar_comando_diskspd(caminho_diskspd, arquivo_teste, perfil, operacao, CFG)
                res = executar_diskspd(cmd, operacao, timeout_exec)
                amostra = {
                    "bloco_num": bloco_num,
                    "perfil_id": perfil["id"],
                    "operacao": operacao,
                    "repeticao": rep,
                    "mbps": res["mbps"],
                    "iops": res["iops"],
                    "lat_media_us": res["lat_media_us"],
                    "lat_p95_us": res["lat_p95_us"],
                    "lat_p99_us": res["lat_p99_us"],
                    "lat_max_us": res["lat_max_us"],
                    "temp_c": None,
                }
                amostras_bloco.append(amostra)
                logger.info(
                    f"  [{rep}/{repeticoes}] {dc.formatar_ptbr(res['mbps'], 2)} MB/s | "
                    f"{dc.formatar_ptbr(res['iops'], 1)} IOPS | "
                    f"Lat media={dc.formatar_ptbr(res['lat_media_us'], 1)}us "
                    f"p95={dc.formatar_ptbr(res['lat_p95_us'], 1)}us "
                    f"p99={dc.formatar_ptbr(res['lat_p99_us'], 1)}us "
                    f"max={dc.formatar_ptbr(res['lat_max_us'], 1)}us"
                )

                if rep < repeticoes and pausa_rep_s > 0:
                    aguardar_com_parada(
                        pausa_rep_s,
                        lambda seg: ui.atualizar(titulo, "Pausa entre repeticoes...", seg),
                    )

            # Leitura de temperatura ao final do bloco
            smart_bloco = coletar_smart(drive)
            temp_bloco = smart_bloco.get("temperatura_c")
            if temp_bloco is not None:
                amostras_temp.append(temp_bloco)
                for a in amostras_bloco:
                    a["temp_c"] = temp_bloco
                logger.info(f"  Temperatura do SSD apos bloco {bloco_num}: {temp_bloco} C")
            amostras.extend(amostras_bloco)

            resumo_parcial = dc.resumir_bloco(amostras_bloco)
            logger.info(
                f"  >> Resumo {rotulo} {operacao}: Mediana {dc.formatar_ptbr(resumo_parcial['mbps_mediana'], 2)} MB/s "
                f"(Max {dc.formatar_ptbr(resumo_parcial['mbps_max'], 2)} | "
                f"CV {dc.formatar_ptbr(resumo_parcial['mbps_cv'], 2)}%)"
            )

            # Cooldown entre blocos (exceto apos o ultimo)
            if idx_bloco < total_blocos - 1 and cooldown_s > 0:
                prox = plano[idx_bloco + 1]
                prox_desc = f"{prox['perfil']['rotulo']} {prox['operacao']}"
                logger.info(f"Aguardando cooldown de {cooldown_s}s antes de {prox_desc}...")
                emit_progress(
                    f"Cooldown ({bloco_num}/{total_blocos})",
                    passo_atual,
                    total_passos,
                    f"Arrefecimento ({cooldown_s}s) antes de {prox_desc}",
                    duracao_s=cooldown_s,
                    aviso="Arrefecimento do SSD — aguarde o proximo bloco",
                )
                aguardar_com_parada(
                    cooldown_s,
                    lambda seg: ui.atualizar(
                        f"Cooldown ({bloco_num}/{total_blocos})",
                        f"Proximo: {prox_desc}",
                        seg,
                    ),
                )

        smart_final = coletar_smart(drive)
        smart_resumo = dc.consolidar_smart(smart_inicial, amostras_temp, smart_final)
        resumos = dc.resumir_todos_blocos(amostras)

        ui.atualizar("Finalizando", "Gerando relatorios CSV...", "--")
        emit_progress("Consolidacao CSV", total_passos, total_passos, "disco.csv e relatorio detalhado")
        salvar_relatorios(DIRETORIO_SAIDA, amostras, resumos, smart_resumo, CFG)

        tabela = dc.formatar_tabela_cdm(resumos, smart_resumo)
        logger.info("\n" + tabela)
        logger.info("=== VALIDACAO DE DISCO CONCLUIDA COM SUCESSO ===")

    except KeyboardInterrupt:
        logger.warning("Execucao interrompida pelo usuario.")
        emit_alert("Teste de disco interrompido pelo usuario", "warn")
        _exit_code = 1
    except Exception as exc:
        logger.error(f"Falha critica durante o teste de disco: {exc}")
        emit_alert(f"Falha no teste de disco: {exc}", "error")
        _exit_code = 1
    finally:
        _encerrar_processo_atual()
        remover_arquivo_seguro(arquivo_teste)
        ui.fechar()


if __name__ == "__main__":
    kb_listener = None
    if kb is not None:
        try:
            kb_listener = kb.Listener(on_press=_on_key_press, on_release=_on_key_release)
            kb_listener.daemon = True
            kb_listener.start()
        except Exception:
            kb_listener = None

    try:
        if is_live_monitor_active():
            class _HeadlessUI:
                def atualizar(self, *_a, **_k):
                    pass

                def fechar(self):
                    pass

            iniciar_teste(_HeadlessUI())
        else:
            ui = MonitorOverlay()
            threading.Thread(target=iniciar_teste, args=(ui,), daemon=True).start()
            ui.root.mainloop()
    finally:
        if kb_listener is not None:
            try:
                kb_listener.stop()
            except Exception:
                pass
    sys.exit(_exit_code)
