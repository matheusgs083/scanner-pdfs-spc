import os, re, csv, logging, pdfplumber, shutil
from datetime import datetime

logging.getLogger("pdfminer").setLevel(logging.ERROR)
PASTA = r"caminho/do/arquivo"

# --- CONFIGURAÇÕES DE REGEX (Mais flexíveis) ---
RX_DOC = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}|\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}")
RX_DATA = re.compile(r"\d{2}/\d{2}/\d{4}")

# Regex de Valor Melhorado: Pega "1.200,00", "1200,00" ou "R$1200,00"
RX_VAL = re.compile(r"(?:[\d\.]*,\d{2})") 

RX_TOT = re.compile(r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*\(?\s*[Tt][Oo][Tt][Aa][Ll]\s*\)?")
RX_CAB = re.compile(r"Data/Hora:\s*(\d{2})\.(\d{2})\.(\d{4})\s*\|\s*(\d{2}:\d{2})")

CORTES = ["Registro de SPC", "Registros de inadimplência - SPC", "Cheques Sem Fundo - CCF", 
          "Registro de Cheque Lojista", "Cheque - Contra Ordem - Outras Ocorrências", "Protestos", 
          "Ações Cíveis", "Falências", "Consultas realizadas", "Limite de crédito", "Alerta de Documentos"]

MAPA = {
    "Consulta Online ao Banco": ("consulta_online_banco_qtd", "consulta_online_banco_ult"),
    "Informações do Poder Judiciário": ("poder_judiciario_qtd", "poder_judiciario_ult"),
    "Cheques Sem Fundo - CCF": ("cheques_sem_fundo_qtd", "cheques_sem_fundo_ult"),
    "Registro de Cheque Lojista": ("registro_cheque_lojista_qtd", "registro_cheque_lojista_ult"),
    "Cheque - Contra Ordem - Outras Ocorrências": ("cheque_contra_ordem_qtd", "cheque_contra_ordem_ult"),
    "Consulta realizada": ("consulta_realizada_qtd", "consulta_realizada_ult"),
    "Alerta de Documentos": ("alerta_documentos_qtd", "alerta_documentos_ult"),
    "Crédito Concedido": ("credito_concedido_qtd", "credito_concedido_ult"),
    "Contra-Ordem": ("contra_ordem_qtd", "contra_ordem_ult")
}

def to_float(v): 
    # Remove tudo que não for número ou vírgula antes de converter
    limpo = re.sub(r"[^\d,]", "", v) 
    return float(limpo.replace(",", ".")) if limpo else 0.0

def fmt_val(v): 
    return f"{int(v):,}.{int(round((v%1)*100)):02d}".replace(",", ".") if v > 0 else None

def get_registros(txt, tit, dt_cab):
    if tit not in txt: return [], None
    bloco = txt.split(tit, 1)[1]
    
    # Corte inteligente para não pegar dados da próxima seção
    corte_idx = len(bloco)
    for c in CORTES:
        if c in bloco and c != tit:
            idx = bloco.find(c)
            if idx < corte_idx: corte_idx = idx
    bloco = bloco[:corte_idx]

    total = (RX_TOT.search(bloco) or [None, None])[1]
    regs, linhas = [], bloco.splitlines()
    
    for i, l in enumerate(linhas):
        dt = (RX_DATA.findall(l) or [None])[0]
        # Pula se não tiver data ou se for a data do cabeçalho repetida
        if not dt or dt == dt_cab: continue
        
        # Procura valor na linha atual e nas 5 seguintes
        val = None
        for j in range(i, min(i+5, len(linhas))):
            matches = RX_VAL.findall(linhas[j])
            if matches:
                # Pega o último match da linha (geralmente o valor é a última coluna)
                # Filtra matches que são datas (ex: 2024,00 não deve ocorrer, mas previne)
                cand = matches[-1]
                if len(cand) > 3: # Mínimo "X,XX"
                    val = cand
                    break
        
        if val: regs.append((dt, val))
            
    return regs, total

def get_resumo(regs, tot_cab):
    uniq = set(regs)
    soma = sum(to_float(v) for _, v in uniq)
    qtd, dates = len(uniq), [datetime.strptime(d, "%d/%m/%Y") for d, _ in uniq]
    return qtd, (max(dates).strftime("%d/%m/%Y") if dates else None), (fmt_val(soma) if soma > 0 else tot_cab)

def processar(path):
    try:
        with pdfplumber.open(path) as pdf: 
            txt = "\n".join(p.extract_text() or "" for p in pdf.pages)
    except Exception as e: 
        print(f" [!] Erro ao abrir {os.path.basename(path)}: {e}")
        return None
    
    # VERIFICAÇÃO DE PDF VAZIO/IMAGEM
    if not txt.strip():
        print(f" [ALERTA] {os.path.basename(path)} parece ser uma IMAGEM (sem texto selecionável). Ignorado.")
        return None

    m_cab = RX_CAB.search(txt)
    dt_full, dt_simple = (f"{m_cab[1]}/{m_cab[2]}/{m_cab[3]} {m_cab[4]}", f"{m_cab[1]}/{m_cab[2]}/{m_cab[3]}") if m_cab else (None, None)
    
    t_spc = "Registros de inadimplência - SPC" if "Registros de inadimplência - SPC" in txt else "Registro de SPC"
    regs, tot = get_registros(txt, t_spc, dt_simple)
    spc_q, spc_u, spc_v = get_resumo(regs, tot)

    row = {"arquivo": os.path.basename(path), "documento": (RX_DOC.search(txt) or [None])[0], 
           "data_ultima_consulta": dt_full, "spc_qtd": spc_q, "spc_ultima_data": spc_u, "spc_total_valor": spc_v}

    for k, (cq, cu) in MAPA.items():
        if k in txt:
            try:
                # Correção do IndexError e split seguro
                p = txt.split(k, 1)[1].splitlines()[:3]
                clean = " ".join(p).replace(":", " ").split()
                row[cq] = next((x for x in clean if x.isdigit() or x=="-"), None)
                row[cu] = next((x for x in clean if x=="-" or re.match(r"\d{2}/\d{4}|\d{2}/\d{2}/\d{4}$", x)), None)
            except:
                row[cq], row[cu] = None, None
        else: row[cq], row[cu] = None, None
    return row

if __name__ == "__main__":
    if not os.path.exists(PASTA):
        print(f"Pasta não encontrada: {PASTA}")
    else:
        pasta_destino = os.path.join(PASTA, "Ja Processados")
        os.makedirs(pasta_destino, exist_ok=True)

        dados, arquivos_para_mover = [], []
        
        for f in sorted(os.listdir(PASTA)):
            caminho_completo = os.path.join(PASTA, f)
            if f.lower().endswith(".pdf") and os.path.isfile(caminho_completo):
                print(f"Lendo: {f}")
                res = processar(caminho_completo)
                if res:
                    dados.append(res)
                    arquivos_para_mover.append(f)

        if dados:
            csv_path = os.path.join(PASTA, f"Consultas spc - {os.path.basename(PASTA)}.csv")
            cols = ["arquivo","documento","data_ultima_consulta","spc_qtd","spc_ultima_data","spc_total_valor"] + [c for v in MAPA.values() for c in v]
            try:
                with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.DictWriter(f, fieldnames=cols, delimiter=";")
                    w.writeheader(); w.writerows(dados)
                print(f"CSV Gerado com sucesso: {csv_path}")

                print("Movendo arquivos processados...")
                for nome_arq in arquivos_para_mover:
                    try:
                        shutil.move(os.path.join(PASTA, nome_arq), os.path.join(pasta_destino, nome_arq))
                    except Exception as e:
                        print(f" [!] Erro ao mover {nome_arq}: {e}")

            except PermissionError:
                print("\n[ERRO] O arquivo CSV está aberto. Feche-o e tente novamente.")
        else: 
            print("Nenhum dado válido extraído.")
