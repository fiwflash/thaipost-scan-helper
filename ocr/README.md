# OCR pipeline: ดึงเลขพัสดุจาก PDF สแกนโดยไม่ใช้ Gemini

ใช้กับไฟล์ `samples/PTM-20261119-0231_52pages.pdf` (PDF 52 หน้า เป็นภาพถ่าย/สแกนทั้งหมด ไม่มี text layer)
อ่านได้ **1,281 เลข** (หน้า 1–51 หน้าละ 25 แถว, หน้า 52 มี 6 แถว) เป็นเลขรูปแบบ `BP` + 9 หลัก + `TH`
ทุกเลขผ่าน check digit S10 และไม่ซ้ำกัน — ไฟล์ PDF ตัวอย่างและผลลัพธ์ทั้งหมดอยู่ใน repo แล้ว

ผลลัพธ์:
- `output/PTM-20261119-0231_52pages_numbers.txt` — เลขล้วน 1 บรรทัด/1 เลข (โหลดเข้า `ThaiPost_ScanHelper.exe` ได้เลย)
- `output/PTM-20261119-0231_52pages_numbers.csv` — เพิ่ม `page,row` และคอลัมน์ `flagged_for_review` สำหรับแถวที่ OCR กำกวมเป็นพิเศษ (23 แถว, ถูกตัดสินด้วย checksum + ลำดับแถว + ภาพขยาย)

## ภาพรวมวิธีการ

1. **Full-page pass** (`run_ocr.py`) — RapidOCR (PP-OCRv6 small, ONNX Runtime CPU) กับภาพต้นฉบับทุกหน้า
   → ได้ตำแหน่งคอลัมน์บาร์โค้ดและข้อความตั้งต้น
2. **Column-strip passes** (`strip_ocr.py` สเกล 1.0 และ 2.0) — fit เส้นกึ่งกลางคอลัมน์บาร์โค้ด `x = a*y + b`
   ตัดเฉพาะแถบคอลัมน์นั้น แล้ว remap ให้ตรง + ขยายภาพ OCR ใหม่ (ลดปัญหาเส้นตาราง/ตัวหนังสือไทยรบกวน)
3. **Targeted row recognition** (`row_rec.py`) — เฉพาะแถวที่ 3 pass แรกยังไม่ได้ข้อสรุปหรือมีข้อขัดแย้ง
   ตัดช่องต่อแถวจาก strip สเกล 3x แล้วรัน recognition-only ด้วย 4 โมเดล:
   `PP-OCRv6 small`, `en_PP-OCRv5_mobile`, `PP-OCRv6 medium`, `ch_PP-OCRv5_server`
4. **Sequence + checksum resolution** (`sequence_solve.py`, `resolve_problem_rows.py`)
   - ทุกแถวเรียงเลขจากน้อยไปมากภายในหน้า (ยกเว้นหน้า 51 แถว 17–25 ซึ่งเป็นคนละบล็อก `BP128528xxx`)
   - เลขทุกตัวต้องเป็น S10 ที่ check digit ถูกต้อง; ช่วงระหว่างแถวที่มั่นใจทำให้เหลือผู้สมัครไม่กี่ค่า
   - เลือกค่าที่ใกล้ข้อความ OCR มากที่สุดและไม่ขัดลำดับ (DP)
5. **Export** (`export_numbers.py`) → ไฟล์ใน `output/`

## ไฟล์ cache ระหว่างขั้นตอน

`raw/ocr_raw.json`, `raw/strip_s1.json`, `raw/strip_s2.json`, `raw/row_rec.json`,
`raw/sequence_dp.json`, `raw/resolved_auto.json` เก็บผลแต่ละขั้นไว้แล้ว จึง export ซ้ำได้ทันที:

```powershell
python ocr\export_numbers.py
```

ต้องมี Python 3.13 + `rapidocr` (3.10.1) + `onnxruntime` + `PyMuPDF` + `opencv-python` + `numpy`
โมเดล ONNX จะถูกดาวน์โหลด/แคชใน `site-packages/rapidocr/models` (รวมกันประมาณ 190 MB)

## ข้อควรรู้

- โมเดล/แพ็กเกจ OCR ยังไม่ได้ฝังอยู่ใน `ThaiPost_ScanHelper.exe` — exe หลักยังเป็นตัวพิมพ์เลขไฟล์เดียวขนาด ~1 MB ตามเดิม
- ไฟล์ PDF นี้ภาพค่อนข้างเบลอ (150 dpi, ถ่ายเอียง/มีเงา) ทำให้ OCR ดิบอ่านตัวเลขผิดได้หลายแบบ;
  การใช้ checksum S10 + ลำดับแถวช่วยแก้ได้เกือบทั้งหมด แต่ถ้ามี PDF ชุดใหม่ควรตรวจ `flagged_for_review` และสุ่มตรวจด้วยตา
- ตัวอักษร `C` ใน OCR มักแทนเลข `0`, เครื่องหมาย `:`/`)` หลัง `BP` มักแทนเลข `1` และ `/`/`<` มักแทน `7`/`4`
  — pipeline ปรับความสับสนเหล่านี้แล้ว
