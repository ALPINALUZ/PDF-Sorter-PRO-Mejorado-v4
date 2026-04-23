# PDF Sorter PRO Mejorado v4

Ajuste fino sobre la v3.

## Mejoras v4
- cálculo de ancho con `fitz.get_text_length`
- más margen interior en la caja REF
- reducción automática más agresiva si la referencia es larga
- mantiene la lógica compacta para varios productos

## Instalación
```bash
cd ~/Downloads
unzip pdf_sorter_pro_improved_v4.zip
cd pdf_sorter_pro_improved_v4
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m streamlit run app.py
```
