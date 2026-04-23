
import io, os, re, zipfile
from dataclasses import dataclass, field
from typing import List, Dict, Tuple

try:
    import fitz
except ModuleNotFoundError:
    import pymupdf as fitz
import streamlit as st

st.set_page_config(page_title="PDF Sorter PRO Mejorado v4", layout="wide")

ALPINALUZ_PREFIXES=["WL","CL","TL","FL","RL","LT","W","C","T","F"]
CATEGORY_ORDER=ALPINALUZ_PREFIXES+["MIXTO","SIN_CLASIFICAR"]
OFFER_SKU_RE=re.compile(r"offer_sku\s*:\s*([A-Za-z0-9+\-]+)",re.I)
NUM_REF_RE=re.compile(r"N[uú]mero de referencia\s*:?\s*([A-Za-z0-9+\-]+)",re.I)
ORDER_RE=re.compile(r"N[uú]mero de pedido\s+([A-Za-z0-9\- ]+)",re.I)

@dataclass
class ProductLine:
    ref_display:str
    qty:str
    source:str

@dataclass
class PairBlock:
    pair_index:int
    label_page_index:int
    slip_page_index:int
    order_number:str
    category:str
    lines:List[ProductLine]=field(default_factory=list)
    original_page_pair:str=""

def normalize_text(s:str)->str:
    if not s: return ""
    reps={"\\u00a0":" ","\\uf0fe":" ","￾":"-","–":"-","—":"-","\\u2010":"-","\\u2011":"-","\\u2012":"-","\\u2013":"-","\\u2014":"-","\\u2015":"-","\\u2212":"-"}
    for a,b in reps.items():
        s=s.replace(a,b)
    return " ".join(s.split()).strip()

def is_alpinaluz_ref(ref:str)->bool:
    u=normalize_text(ref).upper()
    return any(u.startswith(p) for p in ALPINALUZ_PREFIXES)

def classify_category(ref:str)->str:
    u=normalize_text(ref).upper()
    for p in ALPINALUZ_PREFIXES:
        if u.startswith(p): return p
    return "SIN_CLASIFICAR"

def extract_order_number(text:str)->str:
    m=ORDER_RE.search(text)
    return normalize_text(m.group(1)) if m else ""

def dedupe_keep_order(values:List[str])->List[str]:
    out=[]; seen=set()
    for v in values:
        vv=normalize_text(v); key=vv.upper()
        if not vv or key in seen: continue
        seen.add(key); out.append(vv)
    return out

def extract_qty_near_ref(text:str, refs:List[str])->List[str]:
    text=normalize_text(text); qtys=[]
    for ref in refs:
        pats=[
            re.escape(ref)+r"\s+(\d{1,4})\b",
            re.escape(ref)+r".{0,180}?\b(\d{1,4})\s*€",
            r"N[uú]mero de referencia\s*:?\s*"+re.escape(ref)+r".{0,220}?\b(\d{1,4})\b",
        ]
        found=None
        for pat in pats:
            m=re.search(pat,text,re.S)
            if m:
                found=m.group(1); break
        qtys.append(found or "?")
    return qtys

def parse_items_from_text(text:str)->List[ProductLine]:
    text=normalize_text(text)
    offer_refs=dedupe_keep_order([m.group(1) for m in OFFER_SKU_RE.finditer(text)])
    num_refs=dedupe_keep_order([m.group(1) for m in NUM_REF_RE.finditer(text)])
    alp_offer=[r for r in offer_refs if is_alpinaluz_ref(r)]
    alp_num=[r for r in num_refs if is_alpinaluz_ref(r)]
    selected=[]
    if alp_offer: selected.extend((r,"offer_sku") for r in alp_offer)
    elif alp_num: selected.extend((r,"numero_referencia") for r in alp_num)
    elif offer_refs: selected.extend((r,"offer_sku") for r in offer_refs)
    elif num_refs: selected.extend((r,"numero_referencia") for r in num_refs)
    refs_only=[r for r,_ in selected]
    qtys=extract_qty_near_ref(text, refs_only)
    items=[]
    for idx,(ref,source) in enumerate(selected):
        items.append(ProductLine(ref_display=ref, qty=qtys[idx] if idx < len(qtys) else "?", source=source))
    final=[]; seen=set()
    for item in items:
        key=(item.ref_display.upper(), item.qty)
        if key in seen: continue
        seen.add(key); final.append(item)
    return final

def choose_category(items:List[ProductLine])->str:
    cats=sorted(set(classify_category(x.ref_display) for x in items if is_alpinaluz_ref(x.ref_display)), key=lambda x:CATEGORY_ORDER.index(x) if x in CATEGORY_ORDER else 999)
    if len(cats)==1: return cats[0]
    if len(cats)>1: return "MIXTO"
    return "SIN_CLASIFICAR"

def build_pair_blocks(pdf_bytes:bytes)->List[PairBlock]:
    doc=fitz.open(stream=pdf_bytes,filetype="pdf")
    blocks=[]; i=0; pair_idx=1
    while i < len(doc):
        label_idx=i; slip_idx=i+1 if i+1 < len(doc) else i
        slip_text=normalize_text(doc[slip_idx].get_text("text"))
        items=parse_items_from_text(slip_text)
        blocks.append(PairBlock(pair_index=pair_idx,label_page_index=label_idx,slip_page_index=slip_idx,order_number=extract_order_number(slip_text),category=choose_category(items),lines=items,original_page_pair=f"{label_idx+1}-{slip_idx+1}"))
        i += 2; pair_idx += 1
    doc.close()
    return blocks

def split_ref_tokens(ref:str)->List[str]:
    ref=normalize_text(ref)
    parts=re.split(r"([+-])", ref)
    tokens=[]; current=""
    for part in parts:
        if not part: continue
        if part in ("-","+"):
            current=part
        else:
            tokens.append((current+part) if current else part)
            current=""
    return tokens if tokens else [ref]

def wrap_ref_text(ref:str, max_chars_per_line:int=13, max_lines:int=4)->str:
    ref=normalize_text(ref)
    tokens=split_ref_tokens(ref)
    lines=[]; current=""
    for tok in tokens:
        candidate=current+tok if current else tok
        if len(candidate) <= max_chars_per_line:
            current=candidate
        else:
            if current:
                lines.append(current)
            current=tok
    if current:
        lines.append(current)
    while len(lines) > max_lines and max_chars_per_line < len(ref):
        max_chars_per_line += 1
        lines=[]; current=""
        for tok in tokens:
            candidate=current+tok if current else tok
            if len(candidate) <= max_chars_per_line:
                current=candidate
            else:
                if current:
                    lines.append(current)
                current=tok
        if current:
            lines.append(current)
    return "\n".join(lines)

def fit_multiline_fontsize(rect, text, max_size, min_size=6.0, pad_x=10, pad_y=8):
    lines=text.split("\n") if text else [""]
    size=max_size
    while size >= min_size:
        max_w=max((fitz.get_text_length(line, fontname="helv", fontsize=size) for line in lines), default=0)
        total_h=len(lines)*size*1.08
        if max_w <= rect.width - 2*pad_x and total_h <= rect.height - 2*pad_y:
            return size
        size -= 0.5
    return min_size

def draw_text_box_manual(page, rect, text, max_font, min_font, fill=(1,1,1), border=(0,0,0), border_width=1.0):
    page.draw_rect(rect, color=border, fill=fill, width=border_width, overlay=True)
    pad_x=10; pad_y=8
    fs=fit_multiline_fontsize(rect, text, max_font, min_font, pad_x=pad_x, pad_y=pad_y)
    lines=text.split("\n")
    line_h=fs*1.08
    total_h=len(lines)*line_h
    y=rect.y0 + max(pad_y, (rect.height-total_h)/2) + fs*0.85
    for line in lines:
        w=fitz.get_text_length(line, fontname="helv", fontsize=fs)
        x=max(rect.x0+pad_x, rect.x0 + (rect.width-w)/2)
        page.insert_text((x,y), line, fontsize=fs, fontname="helv", color=(0,0,0), overlay=True)
        y += line_h

def highlight_slip_page(page, block, ref_scale, qty_scale):
    if not block.lines: return
    page_w=page.rect.width; page_h=page.rect.height
    margin_left=18; margin_right=18; top_y=258; bottom_margin=22; gap_y=10
    qty_w=max(70, page_w*0.17); gap_x=14; ref_w=page_w-margin_left-margin_right-qty_w-gap_x
    n=len(block.lines)
    available_h=page_h-top_y-bottom_margin-gap_y*max(0,n-1)
    box_h=max(52, available_h/max(n,1))

    longest=max((len(x.ref_display) for x in block.lines), default=0)
    if n==1:
        ref_max=28*ref_scale/5.0 if longest>11 else 31*ref_scale/5.0
        qty_max=42*qty_scale/5.0
        wrap_chars=12 if longest>11 else 14
    elif n==2:
        ref_max=22*ref_scale/5.0
        qty_max=32*qty_scale/5.0
        wrap_chars=12
    elif n==3:
        ref_max=18*ref_scale/5.0
        qty_max=26*qty_scale/5.0
        wrap_chars=11
    else:
        ref_max=15*ref_scale/5.0
        qty_max=20*qty_scale/5.0
        wrap_chars=10

    y=top_y
    for item in block.lines:
        ref_box=fitz.Rect(margin_left,y,margin_left+ref_w,y+box_h)
        qty_box=fitz.Rect(ref_box.x1+gap_x,y,page_w-margin_right,y+box_h)
        ref_text=wrap_ref_text(item.ref_display, wrap_chars, 4)
        draw_text_box_manual(page, ref_box, ref_text, ref_max, 6.0, border_width=1.15)
        draw_text_box_manual(page, qty_box, item.qty or "?", qty_max, 8.0, border_width=1.15)
        y += box_h + gap_y

def draw_summary_page(doc, blocks, original_page_count):
    page=doc.new_page(width=595,height=842); y=44
    page.insert_text((40,y),"RESUMEN DE CLASIFICACIÓN",fontsize=22,fontname="helv"); y+=24
    page.insert_text((40,y),"PDF reordenado por categoría sin separar la pareja etiqueta + albarán.",fontsize=10,fontname="helv"); y+=24
    counts={cat:0 for cat in CATEGORY_ORDER}
    for b in blocks: counts[b.category]=counts.get(b.category,0)+1
    expected_pairs=(original_page_count+1)//2; processed_pairs=len(blocks); categorized_pairs=sum(counts.values()); estado="OK" if expected_pairs==processed_pairs==categorized_pairs else "REVISAR"
    page.insert_text((40,y),"CONTROL DE INTEGRIDAD",fontsize=14,fontname="helv"); y+=20
    for line in [f"Páginas originales: {original_page_count}",f"Parejas esperadas: {expected_pairs}",f"Parejas procesadas: {processed_pairs}",f"Parejas clasificadas: {categorized_pairs}",f"Estado: {estado}"]:
        page.insert_text((50,y),line,fontsize=11,fontname="helv"); y+=16
    y+=8
    page.insert_text((40,y),"Resumen por categoría",fontsize=14,fontname="helv"); y+=22
    for cat in CATEGORY_ORDER:
        if counts.get(cat,0):
            page.insert_text((50,y),cat,fontsize=12,fontname="helv")
            page.insert_text((160,y),f"{counts[cat]} pedido(s)",fontsize=12,fontname="helv")
            y += 18

def draw_separator_page(doc, category, count, mode):
    if mode=="No": return
    page=doc.new_page(width=595,height=842)
    page.draw_rect(page.rect,color=(0,0,0),width=1.2)
    title=category if mode=="Solo código" else f"CATEGORÍA {category}"
    page.insert_text((60,280),title,fontsize=48 if len(title)<14 else 34,fontname="helv")
    page.insert_text((60,370),f"{count} pedido(s)",fontsize=24,fontname="helv")

def reorder_pdf(pdf_bytes:bytes, classify_enabled:bool, add_summary:bool, separator_mode:str, highlight_enabled:bool, ref_scale:float, qty_scale:float):
    src=fitz.open(stream=pdf_bytes,filetype="pdf")
    blocks=build_pair_blocks(pdf_bytes)
    if not classify_enabled:
        for b in blocks: b.category="ORIGINAL"
        grouped={"ORIGINAL":blocks}; category_sequence=["ORIGINAL"]
    else:
        grouped={cat:[] for cat in CATEGORY_ORDER}
        for b in blocks: grouped.setdefault(b.category,[]).append(b)
        category_sequence=[c for c in CATEGORY_ORDER if grouped.get(c)]
    out=fitz.open()
    if add_summary: draw_summary_page(out, blocks, len(src))
    for cat in category_sequence:
        cat_blocks=grouped.get(cat,[])
        if not cat_blocks: continue
        if classify_enabled: draw_separator_page(out, cat, len(cat_blocks), separator_mode)
        for b in cat_blocks:
            out.insert_pdf(src, from_page=b.label_page_index, to_page=b.label_page_index)
            if b.slip_page_index != b.label_page_index:
                if highlight_enabled:
                    tmp=fitz.open()
                    tmp.insert_pdf(src, from_page=b.slip_page_index, to_page=b.slip_page_index)
                    highlight_slip_page(tmp[0], b, ref_scale, qty_scale)
                    out.insert_pdf(tmp, from_page=0, to_page=0)
                    tmp.close()
                else:
                    out.insert_pdf(src, from_page=b.slip_page_index, to_page=b.slip_page_index)
    mem=io.BytesIO(); out.save(mem, garbage=4, deflate=True)
    stats={"original_pages":len(src),"expected_pairs":(len(src)+1)//2,"processed_pairs":len(blocks),"categorized_pairs":len(blocks)}
    out.close(); src.close()
    return mem.getvalue(), blocks, stats

def make_zip(files):
    mem=io.BytesIO()
    with zipfile.ZipFile(mem,"w",zipfile.ZIP_DEFLATED) as zf:
        for name,data in files:
            zf.writestr(name,data)
    return mem.getvalue()

st.title("PDF Sorter PRO Mejorado v4")
st.caption("Ajuste más estricto de tamaño para que la REF no se salga del cuadro.")
with st.sidebar:
    st.header("Opciones")
    classify_enabled=st.checkbox("Clasificar por categoría", value=True)
    add_summary=st.checkbox("Añadir hoja resumen inicial", value=True)
    separator_mode=st.selectbox("Separadores entre categorías", ["Solo código","Texto completo","No"], index=0)
    highlight_enabled=st.checkbox("Destacar referencia y cantidad en albarán", value=True)
    ref_scale=st.slider("Tamaño referencia", 3.0, 8.0, 5.0, 0.1)
    qty_scale=st.slider("Tamaño cantidad", 3.0, 8.0, 5.0, 0.1)

uploads=st.file_uploader("Sube uno o varios PDF", type=["pdf"], accept_multiple_files=True)
if uploads:
    outputs=[]
    for up in uploads:
        data=up.read()
        out_bytes,blocks,stats=reorder_pdf(data, classify_enabled, add_summary, separator_mode, highlight_enabled, ref_scale, qty_scale)
        outputs.append((os.path.splitext(up.name)[0]+"_mejorado_v4.pdf", out_bytes, blocks, stats))
    if len(outputs)==1:
        st.download_button("Descargar PDF procesado", outputs[0][1], outputs[0][0], mime="application/pdf")
    else:
        st.download_button("Descargar ZIP con todos los PDF", make_zip([(n,d) for n,d,_,_ in outputs]), "pdfs_mejorados_v4.zip", mime="application/zip")
    st.subheader("Control de integridad")
    for name,_,blocks,stats in outputs:
        with st.expander(name, expanded=True):
            estado="OK" if stats["expected_pairs"]==stats["processed_pairs"]==stats["categorized_pairs"] else "REVISAR"
            st.write(f"Páginas originales: `{stats['original_pages']}`")
            st.write(f"Parejas esperadas: `{stats['expected_pairs']}`")
            st.write(f"Parejas procesadas: `{stats['processed_pairs']}`")
            st.write(f"Parejas clasificadas: `{stats['categorized_pairs']}`")
            st.write(f"Estado: `{estado}`")
else:
    st.markdown("### Qué mejora esta v4\n- ajuste de fuente más estricto\n- más margen interior\n- referencias largas no se salen del cuadro\n- mantiene la lógica buena de la v3")
