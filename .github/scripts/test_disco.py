"""Teste de regressao: calculos, parser XML e CSVs do Modulo 2 (Testes/_lib/disco_calc.py).

Cobre ordem CrystalDiskMark, montagem de comandos DiskSPD, parser XML real do
DiskSPD v2.2.0 (incluindo linhas WARNING antes de <Results>), parse/consolidacao
SMART, estatisticas (mediana, media, min, max, CV%), config.json + override
local/env, linhas de disco.csv (incluindo aliases legados), CSV detalhado PT-BR
e tabela resumo estilo CrystalDiskMark. Nao executa diskspd.exe nem acessa disco.
Rodar: python -I -X utf8 .github/scripts/test_disco.py
"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Testes" / "_lib"))
import disco_calc as dc  # noqa: E402

falhas = 0


def confere(cond, descricao):
    global falhas
    falhas += not cond
    print(f"  {'OK    ' if cond else 'FALHOU'}  {descricao}")


def perto(a, b, tol=0.05):
    return a is not None and b is not None and abs(a - b) <= tol


# --- Plano de execucao e comandos DiskSPD ------------------------------------
plano = dc.plano_execucao()
confere(len(plano) == 8, f"plano tem 8 blocos (4 perfis x R/W), obtido {len(plano)}")
confere(
    [(b["perfil"]["id"], b["operacao"]) for b in plano] == [
        ("SEQ1M_Q8T1", "Leitura"),
        ("SEQ1M_Q1T1", "Leitura"),
        ("RND4K_Q32T1", "Leitura"),
        ("RND4K_Q1T1", "Leitura"),
        ("SEQ1M_Q8T1", "Escrita"),
        ("SEQ1M_Q1T1", "Escrita"),
        ("RND4K_Q32T1", "Escrita"),
        ("RND4K_Q1T1", "Escrita"),
    ],
    "ordem CrystalDiskMark: todas as leituras primeiro, depois todas as escritas",
)

cfg_pad = dict(dc.PADROES)
cmd_seq_r = dc.montar_comando_diskspd("diskspd.exe", "C:\\teste.dat", dc.PERFIS[0], "Leitura", cfg_pad)
confere(
    "-b1M" in cmd_seq_r and "-o8" in cmd_seq_r and "-t1" in cmd_seq_r
    and "-Su" in cmd_seq_r and "-w0" in cmd_seq_r and "-L" in cmd_seq_r
    and "-Rxml" in cmd_seq_r and "-z" in cmd_seq_r
    and "-r" not in cmd_seq_r and "-Z16M" not in cmd_seq_r,
    "comando SEQ1M Q8T1 Leitura sem -r e sem -Z",
)

cmd_rnd_w = dc.montar_comando_diskspd("diskspd.exe", "C:\\teste.dat", dc.PERFIS[2], "Escrita", cfg_pad)
confere(
    "-b4K" in cmd_rnd_w and "-o32" in cmd_rnd_w and "-t1" in cmd_rnd_w
    and "-r" in cmd_rnd_w and "-w100" in cmd_rnd_w and "-Z16M" in cmd_rnd_w
    and "-Su" in cmd_rnd_w and cmd_rnd_w[-1] == "C:\\teste.dat",
    "comando RND4K Q32T1 Escrita com -r, -w100 e -Z16M",
)

# --- Parser XML do DiskSPD v2.2.0 --------------------------------------------
XML_ESCRITA = """WARNING: Error adjusting token privileges for SeManageVolumePrivilege (error code: 1300)
WARNING: Could not set privileges for setting valid file size; will use a slower method
<Results>
  <TimeSpan>
    <TestTimeSeconds>10.00</TestTimeSeconds>
    <Latency>
      <AverageWriteMilliseconds>0.298</AverageWriteMilliseconds>
      <AverageTotalMilliseconds>0.298</AverageTotalMilliseconds>
      <Bucket><Percentile>95</Percentile><WriteMilliseconds>0.462</WriteMilliseconds><TotalMilliseconds>0.462</TotalMilliseconds></Bucket>
      <Bucket><Percentile>99</Percentile><WriteMilliseconds>1.410</WriteMilliseconds><TotalMilliseconds>1.410</TotalMilliseconds></Bucket>
      <Bucket><Percentile>100</Percentile><WriteMilliseconds>18.479</WriteMilliseconds><TotalMilliseconds>18.479</TotalMilliseconds></Bucket>
    </Latency>
    <Thread>
      <Id>0</Id>
      <Target>
        <BytesCount>20971520000</BytesCount>
        <IOCount>20000</IOCount>
        <ReadBytes>0</ReadBytes>
        <ReadCount>0</ReadCount>
        <WriteBytes>20971520000</WriteBytes>
        <WriteCount>20000</WriteCount>
      </Target>
    </Thread>
  </TimeSpan>
</Results>
"""

res_w = dc.parse_diskspd_xml(XML_ESCRITA, "Escrita")
confere(perto(res_w["mbps"], 2000.0), f"XML escrita MB/s = 2000,0 (obtido {res_w['mbps']})")
confere(perto(res_w["iops"], 2000.0), f"XML escrita IOPS = 2000,0 (obtido {res_w['iops']})")
confere(perto(res_w["lat_media_us"], 298.0), f"XML escrita lat media = 298us (obtido {res_w['lat_media_us']})")
confere(perto(res_w["lat_p95_us"], 462.0), f"XML escrita lat p95 = 462us (obtido {res_w['lat_p95_us']})")
confere(perto(res_w["lat_p99_us"], 1410.0), f"XML escrita lat p99 = 1410us (obtido {res_w['lat_p99_us']})")
confere(perto(res_w["lat_max_us"], 18479.0), f"XML escrita lat max = 18479us (obtido {res_w['lat_max_us']})")

XML_LEITURA = """<Results>
  <TimeSpan>
    <TestTimeSeconds>10.00</TestTimeSeconds>
    <Latency>
      <AverageReadMilliseconds>0.065</AverageReadMilliseconds>
      <Bucket><Percentile>95</Percentile><ReadMilliseconds>0.090</ReadMilliseconds></Bucket>
      <Bucket><Percentile>99</Percentile><ReadMilliseconds>0.120</ReadMilliseconds></Bucket>
      <Bucket><Percentile>100</Percentile><ReadMilliseconds>0.850</ReadMilliseconds></Bucket>
    </Latency>
    <Thread>
      <Id>0</Id>
      <Target>
        <ReadBytes>524288000</ReadBytes>
        <ReadCount>128000</ReadCount>
        <WriteBytes>0</WriteBytes>
        <WriteCount>0</WriteCount>
      </Target>
    </Thread>
    <Thread>
      <Id>1</Id>
      <Target>
        <ReadBytes>524288000</ReadBytes>
        <ReadCount>128000</ReadCount>
        <WriteBytes>0</WriteBytes>
        <WriteCount>0</WriteCount>
      </Target>
    </Thread>
  </TimeSpan>
</Results>"""

res_r = dc.parse_diskspd_xml(XML_LEITURA, "Leitura")
confere(perto(res_r["mbps"], 100.0), f"XML leitura multi-thread soma bytes = 100,0 MB/s (obtido {res_r['mbps']})")
confere(perto(res_r["iops"], 25600.0), f"XML leitura multi-thread soma IOPS = 25600 (obtido {res_r['iops']})")
confere(perto(res_r["lat_p99_us"], 120.0), f"XML leitura lat p99 = 120us (obtido {res_r['lat_p99_us']})")

erro_xml = False
try:
    dc.parse_diskspd_xml("saida invalida sem xml", "Leitura")
except ValueError:
    erro_xml = True
confere(erro_xml, "saida sem <Results> gera ValueError")

# --- SMART / Temperatura -----------------------------------------------------
sm_ini = dc.parse_smart_json(json.dumps({
    "Model": "Samsung SSD 980 PRO 1TB",
    "BusType": "NVMe",
    "MediaType": "SSD",
    "Temp": 41,
    "Wear": 3,
    "PowerOnHours": 1240,
    "ReadErrors": 0,
    "WriteErrors": 0,
}))
sm_fim = dc.parse_smart_json(json.dumps({
    "Model": "Samsung SSD 980 PRO 1TB",
    "BusType": "NVMe",
    "MediaType": "SSD",
    "Temp": 52,
    "Wear": 3,
    "PowerOnHours": 1240,
    "ReadErrors": 0,
    "WriteErrors": 0,
}))
sm_cons = dc.consolidar_smart(sm_ini, [46, 58, 55], sm_fim)
confere(
    sm_cons["temp_inicial"] == 41 and sm_cons["temp_pico"] == 58 and sm_cons["temp_final"] == 52,
    "consolidacao SMART preserva temp inicial (41), pico (58) e final (52)",
)
confere(sm_cons["modelo"] == "Samsung SSD 980 PRO 1TB" and sm_cons["desgaste_pct"] == 3, "SMART modelo e desgaste")

sm_vazio = dc.parse_smart_json('{"Model":null,"Temp":0,"Wear":null}')
confere(sm_vazio["temperatura_c"] is None and sm_vazio["modelo"] is None, "SMART ignora Temp=0 e nulos")
confere(dc.parse_smart_json("nao-json")["modelo"] is None, "SMART tolera saida invalida sem excecao")

# --- Configuracao (config.json + config.local.json + env) --------------------
with tempfile.TemporaryDirectory() as tmp:
    Path(tmp, "config.json").write_text(json.dumps({
        "Disco": {"Drive": "D:", "Repeticoes": 7, "TamanhoArquivoGB": 4, "ModoCache": "Sh"}
    }), encoding="utf-8")
    Path(tmp, "config.local.json").write_text(json.dumps({
        "Disco": {"Repeticoes": 3}
    }), encoding="utf-8")
    c = dc.carregar_config(tmp, ambiente={"HUB_DISCO_DURACAO_S": "2", "HUB_DISCO_TAMANHO_MB": "64"})
    confere(c["Drive"] == "D:\\", f"normaliza drive D: -> D:\\ (obtido {c['Drive']})")
    confere(c["Repeticoes"] == 3, "config.local.json sobrescreve config.json")
    confere(c["DuracaoSeg"] == 2 and c["TamanhoArquivoMB"] == 64, "env HUB_DISCO_* sobrescreve duracao e MB")
    confere(c["ModoCache"] == "Sh", "ModoCache valido preservado")

# --- Estatisticas, CSVs e Tabela CrystalDiskMark -----------------------------
amostras = []
bloco = 0
for op in dc.OPERACOES:
    for p in dc.PERFIS:
        bloco += 1
        base = 2000.0 if p["id"] == "SEQ1M_Q1T1" else 3000.0
        if op == "Escrita":
            base *= 0.8
        for rep in range(1, 6):
            val = base + (rep - 3) * 10.0  # [base-20, base-10, base, base+10, base+20]
            amostras.append({
                "bloco_num": bloco,
                "perfil_id": p["id"],
                "operacao": op,
                "repeticao": rep,
                "mbps": val,
                "iops": val * 2,
                "lat_media_us": 100.0 + rep,
                "lat_p95_us": 200.0 + rep,
                "lat_p99_us": 300.0 + rep,
                "lat_max_us": 1000.0 + rep * 10,
                "temp_c": 45 + bloco,
            })

resumos = dc.resumir_todos_blocos(amostras)
r_leg = resumos[("SEQ1M_Q1T1", "Leitura")]
confere(perto(r_leg["mbps_mediana"], 2000.0) and perto(r_leg["mbps_media"], 2000.0), "mediana e media exatas")
confere(perto(r_leg["mbps_min"], 1980.0) and perto(r_leg["mbps_max"], 2020.0), "min e max exatos")
confere(perto(r_leg["lat_max_us"], 1050.0), "lat_max_us e o maximo absoluto entre repeticoes")

linhas_csv = dc.linhas_disco_csv(resumos, cfg_pad, sm_cons)
mapa = {m: (v, u) for m, v, u in linhas_csv}
confere(mapa["Baterias_Executadas"] == ("5", "un"), "alias legado Baterias_Executadas")
confere(mapa["Leitura_Media"] == ("2000.00", "MB/s"), "alias legado Leitura_Media mapeado de SEQ1M_Q1T1")
confere(mapa["Escrita_Media"] == ("1600.00", "MB/s"), "alias legado Escrita_Media mapeado de SEQ1M_Q1T1")
confere(mapa["SEQ1M_Q8T1_Leitura_Mediana"] == ("3000.00", "MB/s"), "metrica nova SEQ1M_Q8T1_Leitura_Mediana")
confere(mapa["RND4K_Q1T1_Escrita_Latencia_P99"] == ("303.0", "us"), "metrica nova RND4K_Q1T1_Escrita_Latencia_P99")
confere(mapa["Temp_Pico"] == ("58", "C") and mapa["SMART_Desgaste"] == ("3", "%"), "metricas SMART no disco.csv")

det = dc.linhas_detalhado_csv(amostras)
confere(len(det) == 40 and "," in det[0][4], "CSV detalhado gera 40 linhas com decimal PT-BR")

tabela = dc.formatar_tabela_cdm(resumos, sm_cons)
confere(
    "SEQ1M Q8T1" in tabela and "RND4K Q1T1" in tabela and "Pico: 58 C" in tabela and "Mediana" in tabela,
    "tabela resumo estilo CrystalDiskMark contem perfis, mediana e SMART",
)

print(f"\nResultado: {'PASS' if falhas == 0 else f'FAIL ({falhas} falha(s))'}")
sys.exit(1 if falhas else 0)
