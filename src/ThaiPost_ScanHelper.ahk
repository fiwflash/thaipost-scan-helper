#Requires AutoHotkey v2.0
#SingleInstance Force

;@Ahk2Exe-Set Name, ThaiPost Scan Helper
;@Ahk2Exe-Set ProductName, ThaiPost Scan Helper
;@Ahk2Exe-Set FileDescription, Keyboard-only barcode scan helper for Thailand Post
;@Ahk2Exe-Set FileVersion, 1.1.0.0
;@Ahk2Exe-Set ProductVersion, 1.1.0.0
;@Ahk2Exe-Set OriginalFilename, ThaiPost_ScanHelper.exe
;@Ahk2Exe-Set LegalCopyright, Free to use and share

global APP_TITLE := "ตัวช่วยสแกนเลขพัสดุ Thailand Post"
global REG_KEY := "HKCU\Software\PUSScanHelper"
global DEFAULT_DELAY_MS := 1000
global DEFAULT_COUNTDOWN := 3
global DEFAULT_RESUME_SEC := 2
global DEFAULT_AUTOPAUSE := 0
global DEFAULT_LOG := 1
global MAX_DELAY_MS := 3600000
global MAX_COUNTDOWN := 60
global MAX_RESUME_SEC := 30
global MAX_AUTOPAUSE := 100000

global gMain, gTab
global gEdit, gBtnLoad, gBtnClear, gBtnStart, gBtnGuide, gBtnCopy
global gCountLabel, gStatus
global gEditDelay, gEditCountdown, gEditResume, gEditAutoPause, gChkFilter, gChkLog
global gQueueLV, gQueueSummary, gEditStart, gBtnSetStart, gBtnUseSel, gBtnSkipSel, gBtnRestart, gBtnOpenLog
global gGuide := "", gGuideStatus := ""
global gOverlay, gOvTitle, gOvSub
global gRunning := false, gPaused := false, gStop := false, gPauseAuto := false
global gRunResumeSec := 2, gRunAutoPause := 0
global gNums := [], gItemStatus := [], gPointer := 1
global gInputSnapshot := "", gFilterSnapshot := 0, gInputDirty := false, gInputDirtySince := 0
global gLogPath := ""
global gLastCountText := ""

global GEMINI_PROMPT := "
(
คุณคือตัวกรองข้อมูลสำหรับระบบไปรษณีย์ไทย ข้อมูลด้านล่างเป็นข้อความ OCR จากไฟล์ PDF ซึ่งอาจมีตัวอักษรปนกัน ขาดช่วง หรือมีช่องว่าง/ขีดกลาง/ขึ้นบรรทัดใหม่คั่นกลาง

งานของคุณ:
1. ดึงเลขพัสดุไปรษณีย์ไทยออกมาให้ได้มากที่สุด โดยรูปแบบปกติคือ ตัวอักษรภาษาอังกฤษ 2 ตัว + ตัวเลข 9 ตัว + TH (เช่น EX123456789TH) รวม 13 ตัวอักษร
2. ข้ามข้อมูลอื่นที่ไม่ใช่เลขพัสดุ เช่น เลขใบเสร็จ เบอร์โทร วันที่ น้ำหนัก ราคา ชื่อ ที่อยู่
3. ถ้าเลขถูกตัดขึ้นบรรทัดใหม่หรือมีช่องว่าง/ขีดกลางคั่น ให้ประกอบกลับเป็นเลขเดียว
4. แปลงตัวอักษรทั้งหมดเป็นตัวพิมพ์ใหญ่
5. ตัดเลขที่ซ้ำกันออก เหลือเพียงครั้งเดียว โดยเรียงตามลำดับที่พบครั้งแรก
6. ถึงเลขบางตัวจะอ่านไม่ครบหรือดูไม่สมบูรณ์ ก็ให้ส่งออกมาตามที่อ่านได้ ห้ามตัดทิ้ง ห้ามปฏิเสธ และห้ามถามกลับ
7. ถ้าไม่พบเลขที่สมบูรณ์เลย ให้ดึงกลุ่มตัวอักษรหรือตัวเลขที่คาดว่าเป็นเลขพัสดุเท่าที่อ่านได้ออกมาแทน
8. ตอบกลับเป็น "หนึ่งเลขต่อหนึ่งบรรทัด" เท่านั้น ห้ามมีคำอธิบาย ห้ามมีเครื่องหมายคำพูด ห้ามมีเลขลำดับ ห้ามใช้ markdown

ข้อความ OCR:
)"
GEMINI_PROMPT .= "`n"

; ============================================================
; Startup
; ============================================================
BuildMainGui()
BuildOverlay()
OnExit(OnAppExit)

restored := false
if (A_Args.Length >= 1) {
    if FileExist(A_Args[1])
        LoadFileIntoEdit(A_Args[1], true)
    else
        SetStatus("ไม่พบไฟล์ที่ลากมา: " . A_Args[1])
} else {
    restored := RestoreSession()
}

gMain.Show("w800 h620 Center")
WinActivate("ahk_id " . gMain.Hwnd)
if restored {
    gTab.Value := 2
    SelectQueueRow(gPointer)
} else if (A_Args.Length = 0) {
    gEdit.Focus()
}
SetTimer(OnUiTimer, 250)
return

; ============================================================
; GUI
; ============================================================
BuildMainGui() {
    global APP_TITLE, REG_KEY
    global gMain, gTab, gEdit, gBtnLoad, gBtnClear, gBtnStart, gBtnGuide, gBtnCopy
    global gCountLabel, gStatus, gEditDelay, gEditCountdown, gEditResume, gEditAutoPause
    global gChkFilter, gChkLog, gQueueLV, gQueueSummary, gEditStart
    global gBtnSetStart, gBtnUseSel, gBtnSkipSel, gBtnRestart, gBtnOpenLog
    global gNums, gItemStatus, gInputSnapshot, gFilterSnapshot

    settings := LoadSettings()

    gMain := Gui("+OwnDialogs", APP_TITLE)
    gMain.SetFont("s13 Bold", "Segoe UI")
    gMain.AddText("x18 y12 w764", "ตัวช่วยสแกนเลขพัสดุ - Thailand Post")
    gMain.SetFont("s9 Norm c444444", "Segoe UI")
    gMain.AddText("x18 y40 w764", "พิมพ์เลขเหมือนเครื่องสแกนบาร์โค้ด: พิมพ์เลข + Enter วนทีละบรรทัด · มีเลขบรรทัด/สถานะ/หยุดแล้วทำต่อได้ · ไม่ยุ่งกับเบราว์เซอร์")

    gMain.SetFont("s10 Norm", "Segoe UI")
    gTab := gMain.AddTab3("x18 y62 w764 h340", ["  1) รายการ (วาง/โหลด)  ", "  2) คิว & สถานะ  "])

    ; ---------------- Tab 1: input list
    gTab.UseTab(1)
    gMain.SetFont("s11 Norm", "Consolas")
    gEdit := gMain.AddEdit("x36 y96 w716 h198 Multi VScroll", "")
    DllCall("SendMessageW", "Ptr", gEdit.Hwnd, "UInt", 0x00C5, "Ptr", 0, "Ptr", 0, "Ptr")
    gMain.SetFont("s10 Norm", "Segoe UI")
    gBtnLoad := gMain.AddButton("x36 y304 w180 h32", "โหลดไฟล์ .txt / .csv")
    gBtnLoad.OnEvent("Click", OnLoadClick)
    gBtnClear := gMain.AddButton("x224 y304 w96 h32", "ล้างช่อง")
    gBtnClear.OnEvent("Click", OnClearClick)
    gCountLabel := gMain.AddText("x336 y310 w416 h22", "ยังไม่มีเลข - วางหรือโหลดไฟล์ก่อน")
    gMain.SetFont("s9 Norm c666666", "Segoe UI")
    gMain.AddText("x36 y340 w716 h20", "1 บรรทัด = 1 เลข · ตัวเลขบรรทัด/สถานะจะแสดงในแท็บ '2) คิว & สถานะ' อัตโนมัติ")

    ; ---------------- Tab 2: numbered queue + status + resume controls
    gTab.UseTab(2)
    gMain.SetFont("s10 Norm", "Segoe UI")
    gQueueLV := gMain.AddListView("x36 y96 w716 h180 -Multi Grid", ["#", "เลขพัสดุ", "สถานะ"])
    gQueueLV.ModifyCol(1, 62)
    gQueueLV.ModifyCol(1, "Integer")
    gQueueLV.ModifyCol(2, 372)
    gQueueLV.ModifyCol(3, 248)

    gQueueSummary := gMain.AddText("x36 y282 w716 h20", "ทั้งหมด 0 • ส่งแล้ว 0 • ข้าม 0 • รอส่ง 0 • ถัดไป —")
    gMain.SetFont("s9 Norm c333333", "Segoe UI")
    gMain.AddText("x36 y313 w96 h22", "เริ่มที่บรรทัด:")
    gEditStart := gMain.AddEdit("x134 y309 w56 h26 Number", "1")
    gBtnSetStart := gMain.AddButton("x196 y308 w88 h28", "ตั้งจุดเริ่ม")
    gBtnSetStart.OnEvent("Click", OnSetStartClick)
    gBtnUseSel := gMain.AddButton("x290 y308 w164 h28", "ใช้แถวที่เลือกเป็นจุดเริ่ม")
    gBtnUseSel.OnEvent("Click", OnUseSelectedAsStart)
    gBtnSkipSel := gMain.AddButton("x460 y308 w118 h28", "ข้ามแถวที่เลือก")
    gBtnSkipSel.OnEvent("Click", OnSkipSelectedClick)
    gBtnRestart := gMain.AddButton("x584 y308 w168 h28", "เริ่มใหม่ทั้งหมด")
    gBtnRestart.OnEvent("Click", OnRestartClick)
    gMain.AddText("x36 y342 w716 h18", "คลิกแถวในตารางเพื่อเลือก · บรรทัดที่ถูกข้าม/ก่อนจุดเริ่มจะแสดงสถานะ 'ข้าม' · ระหว่างรัน: F8 พัก/ทำต่อ · F9 หยุดแล้วกลับมาที่นี่")

    gTab.UseTab()  ; detach; following controls belong to the main window

    ; ---------------- settings (4 extra rows)
    gMain.SetFont("s10 Norm c000000", "Segoe UI")
    gMain.AddText("x18 y418 w146 h22", "หน่วงหลัง Enter (ms):")
    gEditDelay := gMain.AddEdit("x164 y414 w60 h26 Number", String(settings.delay))
    gMain.AddText("x234 y418 w194 h22", "นับถอยหลังก่อนเริ่ม (วิ):")
    gEditCountdown := gMain.AddEdit("x432 y414 w48 h26 Number", String(settings.countdown))
    gMain.AddText("x490 y418 w206 h22", "นับถอยหลังตอนทำต่อ (วิ):")
    gEditResume := gMain.AddEdit("x700 y414 w46 h26 Number", String(settings.resume))

    gMain.AddText("x18 y448 w242 h22", "พักอัตโนมัติทุก (รายการ, 0=ปิด):")
    gEditAutoPause := gMain.AddEdit("x264 y444 w56 h26 Number", String(settings.autopause))
    gChkFilter := gMain.AddCheckbox("x340 y446 w442 h24", "ดึงเฉพาะเลขรูปแบบ AA123456789TH (ข้ามข้อความอื่นในบรรทัด)")
    gChkFilter.Value := settings.filter

    gChkLog := gMain.AddCheckbox("x18 y476 w560 h24", "บันทึก log CSV ไปที่ Documents\PUSScanHelper\logs")
    gChkLog.Value := settings.log
    gBtnOpenLog := gMain.AddButton("x590 y472 w170 h26", "เปิดโฟลเดอร์ log")
    gBtnOpenLog.OnEvent("Click", OnOpenLogFolder)

    gMain.SetFont("s11 Bold", "Segoe UI")
    gBtnStart := gMain.AddButton("x18 y506 w240 h44", "เริ่มทำงาน")
    gBtnStart.OnEvent("Click", StartRun)
    gMain.SetFont("s10 Norm", "Segoe UI")
    gBtnGuide := gMain.AddButton("x268 y506 w130 h44", "วิธีใช้")
    gBtnGuide.OnEvent("Click", ShowGuide)
    gBtnCopy := gMain.AddButton("x408 y506 w220 h44", "คัดลอก Prompt Gemini")
    gBtnCopy.OnEvent("Click", CopyPromptFromMain)

    gMain.SetFont("s9 Norm c555555", "Segoe UI")
    gStatus := gMain.AddText("x18 y558 w764 h40", "พร้อมใช้งาน")

    gInputSnapshot := gEdit.Value
    gFilterSnapshot := gChkFilter.Value
    gMain.OnEvent("Close", OnMainClose)
    return gMain
}

BuildOverlay() {
    global gOverlay, gOvTitle, gOvSub
    gOverlay := Gui("-Caption +AlwaysOnTop +ToolWindow +E0x08000000", "PUSScanOverlay")
    gOverlay.BackColor := "1F2937"
    gOverlay.MarginX := 0
    gOverlay.MarginY := 0
    gOverlay.SetFont("s12 Bold cFFFFFF", "Segoe UI")
    gOvTitle := gOverlay.AddText("x10 y10 w420 Center", "เตรียมพร้อม")
    gOverlay.SetFont("s9 Norm cD1D5DB", "Segoe UI")
    gOvSub := gOverlay.AddText("x10 y40 w420 Center", "F8 พัก/ทำต่อ  |  F9 หยุด")
    return gOverlay
}

ShowRunOverlay() {
    global gOverlay
    CoordMode("Mouse", "Screen")
    MouseGetPos(&mx, &my)
    left := 0, top := 0, right := A_ScreenWidth, bottom := A_ScreenHeight
    Loop MonitorGetCount() {
        MonitorGetWorkArea(A_Index, &ml, &mt, &mr, &mb)
        if (mx >= ml && mx <= mr && my >= mt && my <= mb) {
            left := ml, top := mt, right := mr, bottom := mb
            break
        }
    }
    width := 440
    x := left + Max(0, (right - left - width) // 2)
    y := top + 14
    gOverlay.Show(Format("NoActivate x{} y{} w{} AutoSize", x, y, width))
}

SetOverlay(title, sub) {
    global gOvTitle, gOvSub
    if (gOvTitle.Value != title)
        gOvTitle.Value := title
    if (gOvSub.Value != sub)
        gOvSub.Value := sub
}

SetStatus(text) {
    global gStatus
    gStatus.Value := text
}

; ============================================================
; Guide / Prompt
; ============================================================
ShowGuide(*) {
    global gGuide, gGuideStatus, GEMINI_PROMPT, APP_TITLE
    if IsObject(gGuide) {
        try {
            if WinExist("ahk_id " . gGuide.Hwnd) {
                gGuide.Show()
                WinActivate("ahk_id " . gGuide.Hwnd)
                return
            }
        }
    }

    guideText := "
(
วิธีใช้

1) เปิดเว็บ https://pus.thailandpost.com/W12/eparcel.php แล้วล็อกอินเองตามปกติ

2) เตรียมรายการเลขพัสดุ
   - ใช้ผลจาก ThaiPost OCR Studio หรือ Gemini (Prompt ด้านล่าง) หรือไฟล์ .txt / .csv
   - วางในแท็บ "1) รายการ (วาง/โหลด)" หรือกด "โหลดไฟล์ .txt / .csv"
   - แท็บ "2) คิว & สถานะ" จะแสดงเลขบรรทัดและสถานะทุกบรรทัด

3) กด "เริ่มทำงาน" แล้วระหว่างนับถอยหลังให้คลิกช่อง "สแกนเลขพัสดุ" ในเว็บ
   - overlay แสดง "ส่งแล้วกี่รายการ • ข้ามกี่รายการ • เหลือกี่รายการ" และบรรทัดถัดไป


คีย์ลัดและพฤติกรรมระหว่างทำงาน
- F8 = พัก / ทำต่อ
  * ตอนพัก overlay บอก "ครั้งต่อไป #N: เลข..."
  * ตอนกด F8 ทำต่อ โปรแกรมจะนับถอยหลัง (ค่าเริ่มต้น 2 วิ) เพื่อให้คลิกช่องสแกนในเว็บก่อน
- F9 = หยุด แล้วหน้าต่างหลักกลับมา จำตำแหน่ง/สถานะไว้ทั้งหมด
- ไม่มีปุ่มข้ามระหว่างรัน (โปรแกรมพิมพ์เร็วกว่าาจะกดทัน) — หากเลขใดใช้ไม่ได้:
  * กด F9 หยุด
  * ในแท็บ "2) คิว & สถานะ" คลิกแถวนั้น แล้วกด "ข้ามแถวที่เลือก"
  * หรือเลือกแถวถัดไปแล้วกด "ใช้แถวที่เลือกเป็นจุดเริ่ม"
  * กดปุ่ม "ทำต่อจาก #N" เพื่อทำงานต่อ
- ปุ่ม "ตั้งจุดเริ่ม" ใช้พิมพ์เลขบรรทัดที่ต้องการเริ่มก็ได้
- ปุ่ม "เริ่มใหม่ทั้งหมด" = ล้างสถานะ ส่งแล้ว/ข้าม/จุดเริ่ม กลับไปบรรทัดแรก
- ถ้าปิดโปรแกรมแล้วเปิดใหม่: ระบบจะจำรายการ/สถานะ/จุดเริ่มจากครั้งก่อนให้อัตโนมัติ
  (เก็บที่ %APPDATA%\PUSScanHelper) แล้วให้กด "ทำต่อจาก #N"


สิ่งที่ควรรู้
- โปรแกรมทำงานแทนคีย์บอร์ดเท่านั้น ไม่ได้อ่านหน้าเว็บ จึงไม่รู้ว่าเว็บประมวลผลเสร็จหรือ reject เลขไหน
  จึงใช้ "หน่วงหลัง Enter" คงที่ที่ตั้งไว้
- แนะนำให้ลองกับ 5-10 เลขก่อน เพื่อดูว่าเว็บรับทันและช่องสแกนยังมีโฟกัสอยู่หรือไม่
- ระหว่างทำงาน อย่าสลับหน้าต่างหรือคลิกที่อื่น เพราะตัวอักษรจะไปพิมพ์ในหน้าต่างที่กำลังแอคทีฟอยู่
- อย่าเปิดโปรแกรมนี้แบบ "Run as administrator" ถ้าเบราว์เซอร์เปิดแบบปกติ
- "พักอัตโนมัติทุก N รายการ" = พักเองเมื่อส่งครบ N รายการ (0 = ปิด) เหมาะกับงานยาวๆ
- "บันทึก log CSV" เขียนไฟล์ที่ Documents\PUSScanHelper\logs\scan_YYYYMMDD_HHMMSS.csv
  (คอลัมน์ line,tracking,status,time · status = sent / skipped)
- ถ้าไฟล์มีข้อความอื่นปน ให้ติ๊ก "ดึงเฉพาะเลขรูปแบบ AA123456789TH"
- ค่าที่ตั้งไว้ถูกจำใน Registry โดยอัตโนมัติ ไม่มีไฟล์ config ให้ดูแล

Prompt สำหรับ Gemini (กดปุ่มด้านล่างเพื่อคัดลอกทั้งหมด แล้ววางข้อความ OCR ต่อท้าย)
--------------------------------------------------------------------------------
)"
    guideText .= GEMINI_PROMPT

    guide := Gui("+OwnDialogs", "วิธีใช้ และ Prompt Gemini")
    guide.SetFont("s10 Norm", "Segoe UI")
    guideEdit := guide.AddEdit("x16 y12 w768 h560 ReadOnly Multi VScroll", guideText)
    DllCall("SendMessageW", "Ptr", guideEdit.Hwnd, "UInt", 0x00C5, "Ptr", 0, "Ptr", 0, "Ptr")
    btnCopy := guide.AddButton("x16 y584 w300 h36", "คัดลอก Prompt สำหรับ Gemini")
    btnCopy.OnEvent("Click", CopyPromptFromGuide)
    btnClose := guide.AddButton("x326 y584 w100 h36", "ปิด")
    btnClose.OnEvent("Click", (*) => CloseGuide())
    gGuideStatus := guide.AddText("x440 y593 w344 h22", "พร้อมใช้งาน")
    guide.OnEvent("Close", (*) => CloseGuide())
    guide.OnEvent("Escape", (*) => CloseGuide())
    gGuide := guide
    guide.Show("w800 h632 Center")
    WinActivate("ahk_id " . guide.Hwnd)
    btnCopy.Focus()
}

CloseGuide() {
    global gGuide, gGuideStatus
    if IsObject(gGuide) {
        try {
            gGuide.Destroy()
        }
    }
    gGuide := ""
    gGuideStatus := ""
}

CopyPromptFromMain(*) {
    global GEMINI_PROMPT
    A_Clipboard := GEMINI_PROMPT
    SetStatus("คัดลอก Prompt แล้ว - วางใน Gemini แล้ววางข้อความ OCR ต่อท้าย")
}

CopyPromptFromGuide(*) {
    global GEMINI_PROMPT, gGuideStatus
    A_Clipboard := GEMINI_PROMPT
    if IsObject(gGuideStatus)
        gGuideStatus.Value := "คัดลอกแล้ว - วางใน Gemini ได้เลย"
}

; ============================================================
; Input / queue management
; ============================================================
OnLoadClick(*) {
    global gMain
    path := FileSelect(, A_Desktop, "เลือกไฟล์เลขพัสดุ (.txt / .csv)", "ไฟล์ข้อความ (*.txt;*.csv;*.log)|*.txt;*.csv;*.log|ทุกไฟล์ (*.*)|*.*")
    if (path = "")
        return
    LoadFileIntoEdit(path, false)
}

OnClearClick(*) {
    global gEdit, gRunning
    if gRunning
        return
    gEdit.Value := ""
    RebuildQueueFromInput("ล้างช่องแล้ว")
    gEdit.Focus()
}

LoadFileIntoEdit(path, quiet) {
    global gEdit, gNums, APP_TITLE
    try {
        text := FileRead(path)
    } catch Error as err {
        if !quiet
            MsgBox("อ่านไฟล์ไม่สำเร็จ:`n" . path . "`n`n" . err.Message, APP_TITLE, "Icon!")
        SetStatus("อ่านไฟล์ไม่สำเร็จ: " . path)
        return false
    }
    gEdit.Value := text
    RebuildQueueFromInput("")
    SetStatus("โหลดไฟล์แล้ว: " . path . " (" . gNums.Length . " รายการ)")
    gEdit.Focus()
    return true
}

ParseNumbers(text, filterOnly) {
    nums := []
    clean := StrReplace(text, Chr(0xFEFF), "")
    clean := StrReplace(clean, "`r`n", "`n")
    clean := StrReplace(clean, "`r", "`n")
    trimChars := " `t" . Chr(0x00A0) . Chr(0x200B) . Chr(0xFEFF)
    pattern := "(?i)(?<![A-Z0-9])[A-Z]{2}[0-9]{9}TH(?![A-Z0-9])"

    for rawLine in StrSplit(clean, "`n") {
        line := Trim(rawLine, trimChars)
        if (line = "")
            continue
        if filterOnly {
            pos := 1
            Loop {
                found := RegExMatch(line, pattern, &m, pos)
                if !found
                    break
                nums.Push(StrUpper(m[0]))
                pos := found + StrLen(m[0])
            }
        } else {
            nums.Push(line)
        }
    }
    return nums
}

JoinNumbers(nums) {
    out := ""
    for i, n in nums
        out .= (i > 1 ? "`r`n" : "") . n
    return out
}

OnUiTimer() {
    global gRunning
    if gRunning
        return
    HandleInputDebounce()
    UpdateCountLabel()
}

HandleInputDebounce() {
    global gEdit, gInputSnapshot, gFilterSnapshot, gInputDirty, gInputDirtySince, gChkFilter
    global gRunning
    same := (StrCompare(gEdit.Value, gInputSnapshot, true) = 0) && (gChkFilter.Value = gFilterSnapshot)
    if same {
        gInputDirty := false
        return
    }
    if !gInputDirty {
        gInputDirty := true
        gInputDirtySince := A_TickCount
        return
    }
    if (A_TickCount - gInputDirtySince >= 550) {
        gInputDirty := false
        RebuildQueueFromInput("รายการเปลี่ยนแล้ว — เริ่มจากบรรทัดที่ 1")
    }
}

EnsureQueueSynced() {
    global gEdit, gInputSnapshot, gFilterSnapshot, gChkFilter, gInputDirty
    if (StrCompare(gEdit.Value, gInputSnapshot, true) != 0) || (gChkFilter.Value != gFilterSnapshot) {
        gInputDirty := false
        RebuildQueueFromInput("")
    }
}

RebuildQueueFromInput(statusMsg := "") {
    global gEdit, gChkFilter, gNums, gItemStatus, gPointer, gInputSnapshot, gFilterSnapshot
    global gInputDirty, gLogPath
    gNums := ParseNumbers(gEdit.Value, gChkFilter.Value)
    gItemStatus := []
    Loop gNums.Length
        gItemStatus.Push(0)
    gPointer := 1
    gLogPath := ""
    gInputSnapshot := gEdit.Value
    gFilterSnapshot := gChkFilter.Value
    gInputDirty := false
    ClearSession()
    RefreshQueueView(0)
    UpdateCountLabel(true)
    if (statusMsg != "") {
        if (gNums.Length > 0)
            SetStatus(statusMsg . " — พร้อมส่ง " . gNums.Length . " เลข")
        else
            SetStatus(statusMsg)
    }
}

UpdateCountLabel(force := false) {
    global gNums, gCountLabel, gLastCountText
    count := gNums.Length
    if (count = 0)
        text := "ยังไม่มีเลข - วางหรือโหลดไฟล์ก่อน"
    else
        text := "พร้อมส่ง " . count . " เลข"
    if (force || text != gLastCountText) {
        gCountLabel.Value := text
        gLastCountText := text
    }
}

; ---------------- queue ListView / status helpers
QueueStatusText(i) {
    global gItemStatus, gPointer
    st := gItemStatus[i]
    if (st = 1)
        return "✓ ส่งแล้ว"
    if (st = 2)
        return "ข้าม"
    if (i = gPointer)
        return "▶ ถัดไป"
    return "รอส่ง"
}

RefreshQueueView(selectRow := -1) {
    global gQueueLV, gNums, gItemStatus
    if !IsObject(gQueueLV)
        return
    prev := 0
    if (selectRow = -1) {
        try prev := gQueueLV.GetNext(0)
    }
    gQueueLV.Opt("-Redraw")
    gQueueLV.Delete()
    Loop gNums.Length {
        i := A_Index
        gQueueLV.Add(, String(i), gNums[i], QueueStatusText(i))
    }
    gQueueLV.Opt("+Redraw")
    sel := (selectRow = -1) ? prev : selectRow
    if (sel >= 1 && sel <= gNums.Length)
        SelectQueueRow(sel)
    UpdateQueueMeta()
}

SelectQueueRow(row) {
    global gQueueLV
    if IsObject(gQueueLV) && row >= 1 && row <= gQueueLV.GetCount() {
        try gQueueLV.Modify(row, "Select Focus Vis")
    }
}

GetSelectedQueueRow() {
    global gQueueLV
    try return gQueueLV.GetNext(0)
    return 0
}

StatusCounts() {
    global gItemStatus, gNums
    sent := 0, skipped := 0
    for s in gItemStatus {
        if (s = 1)
            sent += 1
        else if (s = 2)
            skipped += 1
    }
    total := gNums.Length
    return {sent: sent, skipped: skipped, pending: total - sent - skipped, total: total}
}

NextPendingFrom(idx) {
    global gItemStatus, gNums
    while (idx <= gNums.Length && gItemStatus[idx] != 0)
        idx += 1
    return idx
}

UpdateQueueMeta() {
    global gQueueSummary, gEditStart, gNums, gPointer, gQueueLV
    counts := StatusCounts()
    total := gNums.Length
    nextTxt := (gPointer <= total) ? ("#" . gPointer) : "—"
    if IsObject(gQueueSummary)
        gQueueSummary.Value := "ทั้งหมด " . total . " • ส่งแล้ว " . counts.sent . " • ข้าม " . counts.skipped . " • รอส่ง " . counts.pending . " • ถัดไป " . nextTxt
    if IsObject(gEditStart) {
        if (total > 0) {
            shown := (gPointer <= total) ? gPointer : total
            gEditStart.Value := String(shown)
        } else {
            gEditStart.Value := "1"
        }
    }
    UpdatePrimaryButton()
}

UpdatePrimaryButton() {
    global gBtnStart, gNums, gPointer
    if !IsObject(gBtnStart)
        return
    total := gNums.Length
    if (total > 0 && gPointer > total) {
        gBtnStart.Text := "เสร็จครบแล้ว"
        gBtnStart.Enabled := false
    } else {
        gBtnStart.Enabled := true
        if (gPointer > 1)
            gBtnStart.Text := "ทำต่อจาก #" . gPointer
        else
            gBtnStart.Text := "เริ่มทำงาน"
    }
}

OnSetStartClick(*) {
    global gEditStart, gNums, APP_TITLE, gRunning
    if gRunning
        return
    EnsureQueueSynced()
    total := gNums.Length
    if (total = 0) {
        SetStatus("ยังไม่มีรายการ")
        return
    }
    t := Trim(gEditStart.Value)
    if !RegExMatch(t, "^\d+$") {
        MsgBox("กรุณาพิมพ์เลขบรรทัดเป็นตัวเลข 1 ถึง " . total, APP_TITLE, "Icon!")
        return
    }
    n := Integer(t)
    if (n < 1 || n > total) {
        MsgBox("เลขบรรทัดต้องอยู่ระหว่าง 1 ถึง " . total, APP_TITLE, "Icon!")
        return
    }
    SetPointerTo(n)
}

OnUseSelectedAsStart(*) {
    global gNums, gRunning
    if gRunning
        return
    EnsureQueueSynced()
    sel := GetSelectedQueueRow()
    if (sel < 1 || sel > gNums.Length) {
        SetStatus("ยังไม่ได้เลือกแถวในตารางคิว — คลิกแถวที่ต้องการก่อน")
        return
    }
    SetPointerTo(sel)
}

SetPointerTo(newIdx) {
    global gPointer, gItemStatus, gNums, APP_TITLE
    total := gNums.Length
    if (newIdx < 1 || newIdx > total)
        return false
    if (newIdx = gPointer) {
        RefreshQueueView(newIdx)
        SetStatus("จุดเริ่มอยู่ที่บรรทัด #" . newIdx . " — " . gNums[newIdx])
        return true
    }
    if (newIdx > gPointer) {
        i := gPointer
        while (i < newIdx) {
            if (gItemStatus[i] = 0) {
                gItemStatus[i] := 2
                LogEvent(i, gNums[i], "skipped")
            }
            i += 1
        }
    } else {
        i := newIdx
        while (i < gPointer) {
            gItemStatus[i] := 0
            i += 1
        }
    }
    gPointer := newIdx
    RefreshQueueView(newIdx)
    SaveSession()
    SetStatus("ตั้งจุดเริ่มที่บรรทัด #" . newIdx . " — " . gNums[newIdx] . " (ส่งแล้ว " . StatusCounts().sent . " • ข้าม " . StatusCounts().skipped . ")")
    return true
}

OnSkipSelectedClick(*) {
    global gPointer, gItemStatus, gNums, gRunning
    if gRunning
        return
    EnsureQueueSynced()
    sel := GetSelectedQueueRow()
    if (sel < 1 || sel > gNums.Length) {
        SetStatus("ยังไม่ได้เลือกแถวในตารางคิว — คลิกแถวที่ต้องการข้ามก่อน")
        return
    }
    st := gItemStatus[sel]
    if (st = 1) {
        SetStatus("บรรทัด #" . sel . " ส่งแล้ว — ข้ามไม่ได้")
        return
    }
    if (st = 2) {
        SetStatus("บรรทัด #" . sel . " ถูกข้ามอยู่แล้ว")
        return
    }
    gItemStatus[sel] := 2
    LogEvent(sel, gNums[sel], "skipped")
    if (sel = gPointer)
        gPointer := NextPendingFrom(sel + 1)
    RefreshQueueView(gPointer <= gNums.Length ? gPointer : 0)
    SaveSession()
    if (gPointer <= gNums.Length)
        SetStatus("ข้ามบรรทัด #" . sel . " (" . gNums[sel] . ") — ถัดไป #" . gPointer . ": " . gNums[gPointer])
    else
        SetStatus("ข้ามบรรทัด #" . sel . " (" . gNums[sel] . ") — ไม่มีรายการรอส่งเหลือแล้ว")
}

OnRestartClick(*) {
    global gPointer, gItemStatus, gNums, gLogPath, APP_TITLE, gRunning
    if gRunning
        return
    EnsureQueueSynced()
    if (gNums.Length = 0) {
        SetStatus("ยังไม่มีรายการ")
        return
    }
    hasProgress := (gPointer > 1) || (gLogPath != "")
    if !hasProgress {
        for s in gItemStatus {
            if (s != 0) {
                hasProgress := true
                break
            }
        }
    }
    if hasProgress {
        ok := MsgBox("เริ่มใหม่ตั้งแต่บรรทัดที่ 1?`n`nสถานะ ส่งแล้ว/ข้าม และจุดเริ่มปัจจุบันจะถูกล้างทั้งหมด", APP_TITLE, "YesNo Icon?")
        if (ok != "Yes")
            return
    }
    Loop gNums.Length
        gItemStatus[A_Index] := 0
    gPointer := 1
    gLogPath := ""
    ClearSession()
    RefreshQueueView(1)
    SetStatus("เริ่มใหม่ทั้งหมด — พร้อมส่ง " . gNums.Length . " เลข")
}

; ============================================================
; Settings (registry, so the exe stays a single standalone file)
; ============================================================
LoadSettings() {
    global REG_KEY, DEFAULT_DELAY_MS, DEFAULT_COUNTDOWN, DEFAULT_RESUME_SEC, DEFAULT_AUTOPAUSE
    global DEFAULT_LOG, MAX_DELAY_MS, MAX_COUNTDOWN, MAX_RESUME_SEC, MAX_AUTOPAUSE
    delay := DEFAULT_DELAY_MS
    countdown := DEFAULT_COUNTDOWN
    resume := DEFAULT_RESUME_SEC
    autopause := DEFAULT_AUTOPAUSE
    filter := 0
    logEnabled := DEFAULT_LOG
    try {
        v := RegRead(REG_KEY, "DelayMs", DEFAULT_DELAY_MS)
        if (IsNumber(v) && v >= 0 && v <= MAX_DELAY_MS)
            delay := Integer(v)
        v := RegRead(REG_KEY, "CountdownSec", DEFAULT_COUNTDOWN)
        if (IsNumber(v) && v >= 0 && v <= MAX_COUNTDOWN)
            countdown := Integer(v)
        v := RegRead(REG_KEY, "ResumeSec", DEFAULT_RESUME_SEC)
        if (IsNumber(v) && v >= 0 && v <= MAX_RESUME_SEC)
            resume := Integer(v)
        v := RegRead(REG_KEY, "AutoPauseEvery", DEFAULT_AUTOPAUSE)
        if (IsNumber(v) && v >= 0 && v <= MAX_AUTOPAUSE)
            autopause := Integer(v)
        v := RegRead(REG_KEY, "FilterOnly", 0)
        filter := (IsNumber(v) && v != 0) ? 1 : 0
        v := RegRead(REG_KEY, "LogEnabled", DEFAULT_LOG)
        logEnabled := (IsNumber(v) && v != 0) ? 1 : 0
    } catch {
    }
    return {delay: delay, countdown: countdown, resume: resume, autopause: autopause, filter: filter, log: logEnabled}
}

SaveSettings(delay, countdown, resume, autopause, filter, logEnabled) {
    global REG_KEY
    try {
        RegWrite(Integer(delay), "REG_DWORD", REG_KEY, "DelayMs")
        RegWrite(Integer(countdown), "REG_DWORD", REG_KEY, "CountdownSec")
        RegWrite(Integer(resume), "REG_DWORD", REG_KEY, "ResumeSec")
        RegWrite(Integer(autopause), "REG_DWORD", REG_KEY, "AutoPauseEvery")
        RegWrite(filter ? 1 : 0, "REG_DWORD", REG_KEY, "FilterOnly")
        RegWrite(logEnabled ? 1 : 0, "REG_DWORD", REG_KEY, "LogEnabled")
    } catch {
    }
}

ParseSetting(text) {
    t := Trim(text)
    if !RegExMatch(t, "^\d{1,8}$")
        return -1
    return Integer(t)
}

OnAppExit(*) {
    global gEditDelay, gEditCountdown, gEditResume, gEditAutoPause, gChkFilter, gChkLog
    global DEFAULT_DELAY_MS, DEFAULT_COUNTDOWN, DEFAULT_RESUME_SEC, DEFAULT_AUTOPAUSE, DEFAULT_LOG
    global MAX_DELAY_MS, MAX_COUNTDOWN, MAX_RESUME_SEC, MAX_AUTOPAUSE
    if IsObject(gEditDelay) {
        delay := ParseSetting(gEditDelay.Value)
        if (delay < 0 || delay > MAX_DELAY_MS)
            delay := DEFAULT_DELAY_MS
        countdown := ParseSetting(gEditCountdown.Value)
        if (countdown < 0 || countdown > MAX_COUNTDOWN)
            countdown := DEFAULT_COUNTDOWN
        resume := ParseSetting(gEditResume.Value)
        if (resume < 0 || resume > MAX_RESUME_SEC)
            resume := DEFAULT_RESUME_SEC
        autopause := ParseSetting(gEditAutoPause.Value)
        if (autopause < 0 || autopause > MAX_AUTOPAUSE)
            autopause := DEFAULT_AUTOPAUSE
        SaveSettings(delay, countdown, resume, autopause, gChkFilter.Value ? 1 : 0, gChkLog.Value ? 1 : 0)
    }
    try SaveSession()
    return 0
}

OnMainClose(*) {
    ExitApp()
}

; ============================================================
; Session persistence (resume across app restarts)
; ============================================================
SessionDir() {
    return A_AppData . "\PUSScanHelper"
}
SessionIniPath() {
    return SessionDir() . "\session.ini"
}
SessionItemsPath() {
    return SessionDir() . "\session_items.txt"
}

ClearSession() {
    try FileDelete(SessionIniPath())
    try FileDelete(SessionItemsPath())
}

HasProgress() {
    global gPointer, gItemStatus, gNums
    if (gNums.Length = 0)
        return false
    if (gPointer > 1)
        return true
    for s in gItemStatus {
        if (s != 0)
            return true
    }
    return false
}

SaveSession() {
    global gNums, gItemStatus, gPointer, gChkFilter, gLogPath
    if !IsObject(gNums) || gNums.Length = 0 {
        ClearSession()
        return
    }
    counts := StatusCounts()
    if (!HasProgress() || counts.pending = 0) {
        ClearSession()
        return
    }
    try {
        dir := SessionDir()
        if !DirExist(dir)
            DirCreate(dir)
        f := FileOpen(SessionItemsPath(), "w", "UTF-8-RAW")
        if !IsObject(f)
            return
        for i, n in gNums {
            if (i > 1)
                f.Write("`n")
            f.Write(n)
        }
        f.Close()
        st := ""
        for s in gItemStatus
            st .= String(s)
        ini := SessionIniPath()
        IniWrite(gNums.Length, ini, "session", "Count")
        IniWrite(gPointer, ini, "session", "Pointer")
        IniWrite(st, ini, "session", "Statuses")
        IniWrite(gChkFilter.Value, ini, "session", "Filter")
        IniWrite(gLogPath, ini, "session", "LogPath")
    } catch {
    }
}

RestoreSession() {
    global gNums, gItemStatus, gPointer, gChkFilter, gLogPath
    global gInputSnapshot, gFilterSnapshot, gInputDirty, gEdit
    ini := SessionIniPath()
    itemsPath := SessionItemsPath()
    if !FileExist(ini) || !FileExist(itemsPath) {
        ClearSession()
        return false
    }
    try {
        count := Integer(IniRead(ini, "session", "Count", "0"))
        pointer := Integer(IniRead(ini, "session", "Pointer", "0"))
        st := IniRead(ini, "session", "Statuses", "")
        filter := Integer(IniRead(ini, "session", "Filter", "0"))
        logPath := IniRead(ini, "session", "LogPath", "")
        if (count < 1 || StrLen(st) != count || pointer < 1 || pointer > count)
            throw Error("bad session metadata")
        text := FileRead(itemsPath, "UTF-8")
        text := StrReplace(text, "`r`n", "`n")
        text := StrReplace(text, "`r", "`n")
        nums := StrSplit(text, "`n")
        if (nums.Length != count)
            throw Error("bad session items")
        statuses := []
        i := 1
        while (i <= count) {
            c := SubStr(st, i, 1)
            if (c != "0" && c != "1" && c != "2")
                throw Error("bad session status")
            statuses.Push(Integer(c))
            i += 1
        }
        ; Pointer must point to a pending row; otherwise find next pending or abort.
        while (pointer <= count && statuses[pointer] != 0)
            pointer += 1
        if (pointer > count)
            throw Error("nothing pending")
        gNums := nums
        gItemStatus := statuses
        gPointer := pointer
        gChkFilter.Value := filter ? 1 : 0
        gLogPath := (logPath != "" && FileExist(logPath)) ? logPath : ""
        gEdit.Value := JoinNumbers(nums)
        gInputSnapshot := gEdit.Value
        gFilterSnapshot := gChkFilter.Value
        gInputDirty := false
        UpdateCountLabel(true)
        RefreshQueueView(pointer)
        counts := StatusCounts()
        SetStatus("พบงานค้างจากครั้งก่อน: ส่งแล้ว " . counts.sent . " • ข้าม " . counts.skipped . " • เหลือ " . counts.pending . " — ถัดไป #" . pointer . " (" . gNums[pointer] . ") กดปุ่ม 'ทำต่อจาก #" . pointer . "'")
        return true
    } catch {
        ClearSession()
        return false
    }
}

; ============================================================
; CSV log
; ============================================================
GetLogDir() {
    return A_MyDocuments . "\PUSScanHelper\logs"
}

GetFileName(path) {
    SplitPath(path, &name)
    return name
}

OnOpenLogFolder(*) {
    dir := GetLogDir()
    try {
        if !DirExist(dir)
            DirCreate(dir)
        Run('explorer.exe "' . dir . '"')
    } catch Error as err {
        SetStatus("เปิดโฟลเดอร์ log ไม่สำเร็จ: " . err.Message)
    }
}

EnsureLogFile() {
    global gLogPath, gChkLog
    if !IsObject(gChkLog) || !gChkLog.Value
        return false
    if (gLogPath != "" && FileExist(gLogPath))
        return true
    dir := GetLogDir()
    try {
        if !DirExist(dir)
            DirCreate(dir)
        stamp := FormatTime(, "yyyyMMdd_HHmmss")
        path := dir . "\scan_" . stamp . ".csv"
        n := 1
        while FileExist(path) {
            n += 1
            path := dir . "\scan_" . stamp . "_" . n . ".csv"
        }
        f := FileOpen(path, "w", "UTF-8-RAW")
        if !IsObject(f)
            return false
        f.Write("line,tracking,status,time`n")
        f.Close()
        gLogPath := path
        return true
    } catch {
        gLogPath := ""
        return false
    }
}

LogEvent(idx, num, status) {
    global gLogPath
    if !EnsureLogFile()
        return
    try {
        FileAppend(idx . "," . num . "," . status . "," . FormatTime(, "yyyy-MM-dd HH:mm:ss") . "`n", gLogPath, "UTF-8-RAW")
    } catch {
    }
}

; ============================================================
; Run loop
; ============================================================
OnPauseHotkey(*) {
    global gRunning, gPaused, gPauseAuto
    if gRunning {
        gPaused := !gPaused
        gPauseAuto := false
    }
}

OnStopHotkey(*) {
    global gRunning, gStop
    if gRunning
        gStop := true
}

WaitIfPaused(nextIdx) {
    global gPaused, gStop, gPauseAuto, gRunResumeSec, gRunAutoPause, gNums
    if !gPaused
        return !gStop
    total := gNums.Length
    Loop {
        while (gPaused && !gStop) {
            if gPauseAuto
                title := "พักอัตโนมัติ (ครบ " . gRunAutoPause . " รายการ)"
            else
                title := "พักอยู่ — ถัดไป #" . nextIdx . "/" . total
            SetOverlay(title, gNums[nextIdx] . "  |  F8 ทำต่อ  |  F9 หยุด")
            Sleep(40)
        }
        if gStop
            return false
        rem := gRunResumeSec * 1000
        last := A_TickCount
        while (rem > 0 && !gStop && !gPaused) {
            SetOverlay("ทำต่อในอีก " . Ceil(rem / 1000) . " วินาที", "#" . nextIdx . ": " . gNums[nextIdx] . "  |  คลิกช่องสแกนในเว็บ  |  F9 หยุด")
            Sleep(40)
            now := A_TickCount
            rem -= now - last
            last := now
        }
        if gStop
            return false
        if !gPaused
            break
        ; F8 pressed again during resume countdown: loop back to pause wait.
    }
    gPauseAuto := false
    return true
}

StartRun(*) {
    global APP_TITLE, MAX_DELAY_MS, MAX_COUNTDOWN, MAX_RESUME_SEC, MAX_AUTOPAUSE
    global gEdit, gChkFilter, gChkLog, gEditDelay, gEditCountdown, gEditResume, gEditAutoPause
    global gBtnStart, gTab, gMain, gOverlay, gStatus
    global gRunning, gPaused, gStop, gPauseAuto
    global gRunResumeSec, gRunAutoPause
    global gNums, gItemStatus, gPointer
    global gEditStart, gLogPath

    if gRunning
        return

    EnsureQueueSynced()
    if (gNums.Length = 0) {
        SetStatus("ยังไม่มีเลขที่จะส่ง")
        MsgBox("ยังไม่มีเลขที่จะส่ง`n`nวางเลขในแท็บ '1) รายการ' หรือกดโหลดไฟล์ก่อนครับ", APP_TITLE, "Icon!")
        gTab.Value := 1
        gEdit.Focus()
        return
    }
    while (gPointer <= gNums.Length && gItemStatus[gPointer] != 0)
        gPointer += 1
    if (gPointer > gNums.Length) {
        MsgBox("รายการนี้ส่งครบทุกบรรทัดแล้ว — กด 'เริ่มใหม่ทั้งหมด' ก่อนถ้าต้องการส่งซ้ำ", APP_TITLE, "Icon!")
        return
    }

    delayMs := ParseSetting(gEditDelay.Value)
    if (delayMs < 0 || delayMs > MAX_DELAY_MS) {
        MsgBox('ค่า "หน่วงหลัง Enter (ms)" ต้องเป็นตัวเลข 0 ถึง ' . MAX_DELAY_MS, APP_TITLE, "Icon!")
        gEditDelay.Focus()
        return
    }
    countdownSec := ParseSetting(gEditCountdown.Value)
    if (countdownSec < 0 || countdownSec > MAX_COUNTDOWN) {
        MsgBox('ค่า "นับถอยหลังก่อนเริ่ม (วินาที)" ต้องเป็นตัวเลข 0 ถึง ' . MAX_COUNTDOWN, APP_TITLE, "Icon!")
        gEditCountdown.Focus()
        return
    }
    resumeSec := ParseSetting(gEditResume.Value)
    if (resumeSec < 0 || resumeSec > MAX_RESUME_SEC) {
        MsgBox('ค่า "นับถอยหลังตอนทำต่อ (วินาที)" ต้องเป็นตัวเลข 0 ถึง ' . MAX_RESUME_SEC, APP_TITLE, "Icon!")
        gEditResume.Focus()
        return
    }
    autoPauseEvery := ParseSetting(gEditAutoPause.Value)
    if (autoPauseEvery < 0 || autoPauseEvery > MAX_AUTOPAUSE) {
        MsgBox('ค่า "พักอัตโนมัติทุก (รายการ)" ต้องเป็นตัวเลข 0 ถึง ' . MAX_AUTOPAUSE . ' (0 = ปิด)', APP_TITLE, "Icon!")
        gEditAutoPause.Focus()
        return
    }

    gEditDelay.Value := String(delayMs)
    gEditCountdown.Value := String(countdownSec)
    gEditResume.Value := String(resumeSec)
    gEditAutoPause.Value := String(autoPauseEvery)
    SaveSettings(delayMs, countdownSec, resumeSec, autoPauseEvery, gChkFilter.Value ? 1 : 0, gChkLog.Value ? 1 : 0)

    gPaused := false
    gStop := false
    gPauseAuto := false
    gRunResumeSec := resumeSec
    gRunAutoPause := autoPauseEvery
    gRunning := true

    try {
        Hotkey("F8", OnPauseHotkey, "On")
        Hotkey("F9", OnStopHotkey, "On")
    } catch Error as err {
        gRunning := false
        MsgBox("ลงทะเบียนคีย์ลัด F8/F9 ไม่สำเร็จ: " . err.Message, APP_TITLE, "Icon!")
        return
    }

    gMain.Hide()

    errorText := ""
    total := gNums.Length
    idx := gPointer
    sentThisRun := 0
    autoCount := 0

    try {
        ShowRunOverlay()

        ; Countdown before the first item: tells user which line will start.
        if (countdownSec > 0) {
            rem := countdownSec * 1000
            last := A_TickCount
            while (rem > 0 && !gStop) {
                if gPaused {
                    if !WaitIfPaused(idx)
                        break
                    rem := 0
                    break
                }
                SetOverlay("เริ่มในอีก " . Ceil(rem / 1000) . " วินาที — เริ่มที่ #" . idx . "/" . total, gNums[idx] . "  |  คลิกช่องสแกนในเว็บ  |  F9 หยุด")
                Sleep(40)
                now := A_TickCount
                rem -= now - last
                last := now
            }
        }

        while !gStop {
            ; Skip rows already marked skipped (e.g., user skipped a future row before starting).
            while (idx <= total && gItemStatus[idx] != 0)
                idx += 1
            if (idx > total) {
                gPointer := total + 1
                break
            }
            gPointer := idx
            if gPaused {
                if !WaitIfPaused(idx)
                    break
            }

            num := gNums[idx]
            SetOverlay("กำลังส่ง #" . idx . " / " . total, num . "  |  F8 พัก  |  F9 หยุด")
            TypeText(num)
            gItemStatus[idx] := 1
            LogEvent(idx, num, "sent")
            sentThisRun += 1
            idx += 1
            gPointer := NextPendingFrom(idx)
            if (Mod(sentThisRun, 25) = 0)
                SaveSession()
            if gStop
                break

            nextIdx := gPointer
            counts := StatusCounts()
            if (nextIdx > total)
                SetOverlay("ส่งแล้ว " . counts.sent . " / " . total . " · ข้าม " . counts.skipped . " · เหลือ 0", "ส่งครบทุกบรรทัดแล้ว — รอเว็บประมวลผลสักครู่")
            else
                SetOverlay("ส่งแล้ว " . counts.sent . " / " . total . " · ข้าม " . counts.skipped . " · เหลือ " . counts.pending, "ถัดไป #" . nextIdx . ": " . gNums[nextIdx] . "  |  F8 พัก  |  F9 หยุด")

            ; Delay after every Enter (including the last) so the page can catch up,
            ; interruptible by F8/F9.
            wait := delayMs
            last := A_TickCount
            while (wait > 0 && !gStop) {
                if gPaused
                    break
                Sleep(20)
                now := A_TickCount
                wait -= now - last
                last := now
            }
            if gStop
                break
            if (nextIdx > total)
                break
            if (gRunAutoPause > 0) {
                autoCount += 1
                if (!gPaused && autoCount >= gRunAutoPause) {
                    autoCount := 0
                    gPaused := true
                    gPauseAuto := true
                }
            }
        }
    } catch Error as err {
        errorText := err.Message
    } finally {
        try {
            Hotkey("F8", OnPauseHotkey, "Off")
            Hotkey("F9", OnStopHotkey, "Off")
        }
        gOverlay.Hide()
        gRunning := false
        gPaused := false
        gPauseAuto := false
        gPointer := NextPendingFrom(gPointer)
        gMain.Show()
        WinActivate("ahk_id " . gMain.Hwnd)
        try gTab.Value := 2
        counts := StatusCounts()
        if (errorText = "" && counts.pending = 0)
            ClearSession()
        else
            SaveSession()
        RefreshQueueView(gPointer <= total ? gPointer : 0)

        suffix := (gLogPath != "") ? " · log: " . GetFileName(gLogPath) : ""
        if (errorText != "") {
            SetStatus("ส่งคีย์ไม่สำเร็จ - " . errorText . " (ส่งแล้ว " . counts.sent . " • ข้าม " . counts.skipped . " • เหลือ " . counts.pending . ")")
            SoundBeep(400, 300)
            MsgBox("ส่งคีย์ไม่สำเร็จ: " . errorText . "`n`nถ้าเบราว์เซอร์ถูกเปิดแบบ Run as administrator อยู่ ให้ปิดแล้วเปิดใหม่ตามปกติ (ไม่ต้องรันโปรแกรมนี้เป็นผู้ดูแลระบบ)", APP_TITLE, "Icon!")
        } else if (counts.pending = 0) {
            SetStatus("เสร็จแล้ว: ส่งแล้ว " . counts.sent . " • ข้าม " . counts.skipped . " จากทั้งหมด " . total . " รายการ" . suffix)
            SoundBeep(1300, 150)
        } else {
            SetStatus("หยุดแล้ว: ส่งแล้ว " . counts.sent . " • ข้าม " . counts.skipped . " • เหลือ " . counts.pending . " — ถัดไป #" . gPointer . " (" . gNums[gPointer] . ")" . suffix)
            SoundBeep(500, 160)
        }
    }
}

; ============================================================
; Keyboard emulation (layout-independent Unicode + Enter)
; ============================================================
TypeText(text) {
    INPUT_KEYBOARD := 1
    KEYEVENTF_KEYUP := 0x0002
    KEYEVENTF_UNICODE := 0x0004
    VK_RETURN := 0x0D

    is64 := (A_PtrSize = 8)
    inputSize := is64 ? 40 : 28
    offVk := is64 ? 8 : 4
    offScan := offVk + 2
    offFlags := offVk + 4

    eventCount := StrLen(text) * 2 + 2
    buf := Buffer(inputSize * eventCount, 0)
    pos := 0

    Loop Parse, text {
        code := Ord(A_LoopField)

        off := pos * inputSize
        NumPut("UInt", INPUT_KEYBOARD, buf, off)
        NumPut("UShort", 0, buf, off + offVk)
        NumPut("UShort", code, buf, off + offScan)
        NumPut("UInt", KEYEVENTF_UNICODE, buf, off + offFlags)
        pos += 1

        off := pos * inputSize
        NumPut("UInt", INPUT_KEYBOARD, buf, off)
        NumPut("UShort", 0, buf, off + offVk)
        NumPut("UShort", code, buf, off + offScan)
        NumPut("UInt", KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, buf, off + offFlags)
        pos += 1
    }

    ; Enter keydown
    off := pos * inputSize
    NumPut("UInt", INPUT_KEYBOARD, buf, off)
    NumPut("UShort", VK_RETURN, buf, off + offVk)
    NumPut("UInt", 0, buf, off + offFlags)
    pos += 1

    ; Enter keyup
    off := pos * inputSize
    NumPut("UInt", INPUT_KEYBOARD, buf, off)
    NumPut("UShort", VK_RETURN, buf, off + offVk)
    NumPut("UInt", KEYEVENTF_KEYUP, buf, off + offFlags)
    pos += 1

    sent := DllCall("SendInput", "UInt", eventCount, "Ptr", buf.Ptr, "Int", inputSize, "UInt")
    if (sent != eventCount) {
        err := A_LastError
        throw Error("SendInput ส่งได้ " . sent . "/" . eventCount . " event (error " . err . ")")
    }
}
