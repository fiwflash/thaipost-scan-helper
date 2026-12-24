#Requires AutoHotkey v2.0
#SingleInstance Force

;@Ahk2Exe-Set Name, ThaiPost Scan Helper
;@Ahk2Exe-Set ProductName, ThaiPost Scan Helper
;@Ahk2Exe-Set FileDescription, Keyboard-only barcode scan helper for Thailand Post
;@Ahk2Exe-Set FileVersion, 1.0.0.0
;@Ahk2Exe-Set ProductVersion, 1.0.0.0
;@Ahk2Exe-Set OriginalFilename, ThaiPost_ScanHelper.exe
;@Ahk2Exe-Set LegalCopyright, Free to use and share

global APP_TITLE := "ตัวช่วยสแกนเลขพัสดุ Thailand Post"
global REG_KEY := "HKCU\Software\PUSScanHelper"
global DEFAULT_DELAY_MS := 1000
global DEFAULT_COUNTDOWN := 3
global MAX_DELAY_MS := 3600000
global MAX_COUNTDOWN := 60

global gMain, gEdit, gBtnLoad, gBtnClear, gBtnStart, gBtnGuide, gBtnCopy
global gCountLabel, gStatus, gEditDelay, gEditCountdown, gChkFilter
global gGuide := "", gGuideStatus := ""
global gOverlay, gOvTitle, gOvSub
global gRunning := false, gPaused := false, gStop := false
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

if (A_Args.Length >= 1) {
    if FileExist(A_Args[1])
        LoadFileIntoEdit(A_Args[1], true)
    else
        SetStatus("ไม่พบไฟล์ที่ลากมา: " . A_Args[1])
}

gMain.Show("w740 h524 Center")
WinActivate("ahk_id " . gMain.Hwnd)
gEdit.Focus()
UpdateCountLabel(true)
SetTimer(UpdateCountLabel, 300)
return

; ============================================================
; GUI
; ============================================================
BuildMainGui() {
    global APP_TITLE, gMain, gEdit, gBtnLoad, gBtnClear, gBtnStart, gBtnGuide, gBtnCopy
    global gCountLabel, gStatus, gEditDelay, gEditCountdown, gChkFilter

    settings := LoadSettings()

    gMain := Gui("+OwnDialogs", APP_TITLE)

    gMain.SetFont("s13 Bold", "Segoe UI")
    gMain.AddText("x18 y14 w704", "ตัวช่วยสแกนเลขพัสดุ - Thailand Post")

    gMain.SetFont("s9 Norm c444444", "Segoe UI")
    gMain.AddText("x18 y44 w704", "พิมพ์เลขเหมือนเครื่องสแกนบาร์โค้ด: พิมพ์เลข + Enter วนทีละบรรทัด โดยไม่ยุ่งกับเบราว์เซอร์")

    gMain.SetFont("s10 Norm c000000", "Segoe UI")
    gMain.AddText("x18 y74 w704", "1) วางเลขพัสดุ (1 บรรทัด = 1 เลข) หรือโหลดไฟล์ .txt / .csv")

    gMain.SetFont("s11 Norm", "Consolas")
    gEdit := gMain.AddEdit("x18 y98 w704 h200 Multi VScroll", "")
    ; EM_SETLIMITTEXT: allow long lists (0 = no explicit limit for multiline edits)
    DllCall("SendMessageW", "Ptr", gEdit.Hwnd, "UInt", 0x00C5, "Ptr", 0, "Ptr", 0, "Ptr")

    gMain.SetFont("s10 Norm", "Segoe UI")
    gBtnLoad := gMain.AddButton("x18 y306 w176 h32", "โหลดไฟล์ .txt / .csv")
    gBtnLoad.OnEvent("Click", OnLoadClick)
    gBtnClear := gMain.AddButton("x202 y306 w92 h32", "ล้างช่อง")
    gBtnClear.OnEvent("Click", OnClearClick)
    gMain.SetFont("s10 Norm c444444", "Segoe UI")
    gCountLabel := gMain.AddText("x306 y312 w416 h22", "ยังไม่มีเลข - วางหรือโหลดไฟล์ก่อน")

    gMain.SetFont("s10 Norm c000000", "Segoe UI")
    gMain.AddText("x18 y350 w150 h22", "หน่วงหลัง Enter (ms):")
    gEditDelay := gMain.AddEdit("x172 y346 w72 h26 Number", String(settings.delay))
    gMain.AddText("x262 y350 w222 h22", "นับถอยหลังก่อนเริ่ม (วินาที):")
    gEditCountdown := gMain.AddEdit("x488 y346 w58 h26 Number", String(settings.countdown))
    gChkFilter := gMain.AddCheckbox("x18 y384 w704 h24", "ดึงเฉพาะเลขพัสดุรูปแบบ AA123456789TH (ข้ามข้อความอื่นในบรรทัด)")
    gChkFilter.Value := settings.filter

    gMain.SetFont("s11 Bold", "Segoe UI")
    gBtnStart := gMain.AddButton("x18 y420 w200 h46", "เริ่มทำงาน")
    gBtnStart.OnEvent("Click", StartRun)

    gMain.SetFont("s10 Norm", "Segoe UI")
    gBtnGuide := gMain.AddButton("x228 y420 w160 h46", "วิธีใช้")
    gBtnGuide.OnEvent("Click", ShowGuide)
    gBtnCopy := gMain.AddButton("x398 y420 w220 h46", "คัดลอก Prompt Gemini")
    gBtnCopy.OnEvent("Click", CopyPromptFromMain)

    gMain.SetFont("s9 Norm c555555", "Segoe UI")
    gStatus := gMain.AddText("x18 y478 w704 h22", "พร้อมใช้งาน")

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
   - ถ้าเป็นไฟล์ PDF: ใช้โปรแกรม OCR ฟรีอ่าน PDF เป็นข้อความ แล้วคัดลอกข้อความออกมา
   - เปิดแชต Gemini ใหม่ กดปุ่ม "คัดลอก Prompt สำหรับ Gemini" ด้านล่าง แล้ววางใน Gemini
   - วางข้อความ OCR ต่อท้าย Prompt แล้วส่งให้ Gemini
   - คัดลอกเฉพาะตัวเลขที่ Gemini ตอบ มาวางในช่องเลขของโปรแกรมนี้
     (หรือบันทึกเป็นไฟล์ .txt / .csv แล้วกด "โหลดไฟล์ .txt / .csv" ก็ได้)

3) กด "เริ่มทำงาน" แล้วระหว่างนับถอยหลังให้คลิกช่อง "สแกนเลขพัสดุ" ในเว็บ

4) โปรแกรมจะพิมพ์เลข + Enter วนไปเรื่อยๆ จนครบทุกเลข


คีย์ลัดระหว่างทำงาน
- F8 = พัก / ทำต่อ
- F9 = หยุด (เลขทั้งหมดในช่องหลักยังอยู่ครบ)
- ถ้าหยุดแล้วอยากเริ่มใหม่ ให้กด "เริ่มทำงาน" อีกครั้ง (จะเริ่มจากเลขตัวแรก)


สิ่งที่ควรรู้
- โปรแกรมนี้ทำงานแทนคีย์บอร์ดเท่านั้น ไม่ได้อ่านหน้าเว็บ และไม่รู้ว่าเว็บประมวลผลเสร็จหรือยัง
  จึงใช้ "หน่วงหลัง Enter" คงที่ที่ตั้งไว้
- แนะนำให้ลองกับ 5-10 เลขก่อน เพื่อดูว่าเว็บรับทันและช่องสแกนยังมีโฟกัสอยู่หรือไม่ แล้วค่อยเพิ่มจำนวน
- ระหว่างทำงาน อย่าสลับหน้าต่างหรือคลิกที่อื่น เพราะตัวอักษรจะไปพิมพ์ในหน้าต่างที่กำลังแอคทีฟอยู่
- อย่าเปิดโปรแกรมนี้แบบ "Run as administrator" ถ้าเบราว์เซอร์เปิดแบบปกติ
  (Windows จะบล็อกการส่งคีย์ข้ามระดับสิทธิ์)
- ถ้าเว็บยังไม่ทันรับ ให้เพิ่มค่า "หน่วงหลัง Enter" เช่น 1500-3000 ms
- ถ้าไฟล์หรือข้อความมีข้อความอื่นปน และเลขเป็นรูปแบบมาตรฐาน ให้ติ๊ก
  "ดึงเฉพาะเลขพัสดุรูปแบบ AA123456789TH"
- ค่าที่ตั้งไว้ (หน่วง / นับถอยหลัง / ติ๊กกรอง) ถูกจำไว้ในเครื่องอัตโนมัติ
  ไม่มีไฟล์ config ให้ดูแล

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
; Input handling
; ============================================================
OnLoadClick(*) {
    global gMain
    path := FileSelect(, A_Desktop, "เลือกไฟล์เลขพัสดุ (.txt / .csv)", "ไฟล์ข้อความ (*.txt;*.csv;*.log)|*.txt;*.csv;*.log|ทุกไฟล์ (*.*)|*.*")
    if (path = "")
        return
    LoadFileIntoEdit(path, false)
}

OnClearClick(*) {
    global gEdit
    gEdit.Value := ""
    gEdit.Focus()
    SetStatus("ล้างช่องแล้ว")
    UpdateCountLabel(true)
}

LoadFileIntoEdit(path, quiet) {
    global gEdit, APP_TITLE
    try {
        text := FileRead(path)
    } catch Error as err {
        if !quiet
            MsgBox("อ่านไฟล์ไม่สำเร็จ:`n" . path . "`n`n" . err.Message, APP_TITLE, "Icon!")
        SetStatus("อ่านไฟล์ไม่สำเร็จ: " . path)
        return false
    }
    gEdit.Value := text
    gEdit.Focus()
    SetStatus("โหลดไฟล์แล้ว: " . path)
    UpdateCountLabel(true)
    return true
}

UpdateCountLabel(force := false) {
    global gRunning, gEdit, gChkFilter, gCountLabel, gLastCountText
    if gRunning
        return
    count := ParseNumbers(gEdit.Value, gChkFilter.Value).Length
    if (count = 0)
        text := "ยังไม่มีเลข - วางหรือโหลดไฟล์ก่อน"
    else
        text := "พร้อมส่ง " . count . " เลข"
    if (force || text != gLastCountText) {
        gCountLabel.Value := text
        gLastCountText := text
    }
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

; ============================================================
; Settings (registry, so the exe stays a single standalone file)
; ============================================================
LoadSettings() {
    global REG_KEY, DEFAULT_DELAY_MS, DEFAULT_COUNTDOWN, MAX_DELAY_MS, MAX_COUNTDOWN
    delay := DEFAULT_DELAY_MS
    countdown := DEFAULT_COUNTDOWN
    filter := 0
    try {
        v := RegRead(REG_KEY, "DelayMs", DEFAULT_DELAY_MS)
        if (IsNumber(v) && v >= 0 && v <= MAX_DELAY_MS)
            delay := Integer(v)
        v := RegRead(REG_KEY, "CountdownSec", DEFAULT_COUNTDOWN)
        if (IsNumber(v) && v >= 0 && v <= MAX_COUNTDOWN)
            countdown := Integer(v)
        v := RegRead(REG_KEY, "FilterOnly", 0)
        filter := (IsNumber(v) && v != 0) ? 1 : 0
    } catch {
    }
    return {delay: delay, countdown: countdown, filter: filter}
}

SaveSettings(delay, countdown, filter) {
    global REG_KEY
    try {
        RegWrite(Integer(delay), "REG_DWORD", REG_KEY, "DelayMs")
        RegWrite(Integer(countdown), "REG_DWORD", REG_KEY, "CountdownSec")
        RegWrite(filter ? 1 : 0, "REG_DWORD", REG_KEY, "FilterOnly")
    } catch {
    }
}

OnAppExit(*) {
    global gEditDelay, gEditCountdown, gChkFilter, DEFAULT_DELAY_MS, DEFAULT_COUNTDOWN, MAX_DELAY_MS, MAX_COUNTDOWN
    if IsObject(gEditDelay) {
        delay := ParseSetting(gEditDelay.Value)
        if (delay < 0 || delay > MAX_DELAY_MS)
            delay := DEFAULT_DELAY_MS
        countdown := ParseSetting(gEditCountdown.Value)
        if (countdown < 0 || countdown > MAX_COUNTDOWN)
            countdown := DEFAULT_COUNTDOWN
        SaveSettings(delay, countdown, gChkFilter.Value ? 1 : 0)
    }
    return 0
}

ParseSetting(text) {
    t := Trim(text)
    if !RegExMatch(t, "^\d{1,8}$")
        return -1
    return Integer(t)
}

OnMainClose(*) {
    ExitApp()
}

; ============================================================
; Run loop
; ============================================================
StartRun(*) {
    global APP_TITLE, MAX_DELAY_MS, MAX_COUNTDOWN
    global gEdit, gChkFilter, gEditDelay, gEditCountdown, gStatus
    global gRunning, gPaused, gStop, gMain, gOverlay

    if gRunning
        return

    nums := ParseNumbers(gEdit.Value, gChkFilter.Value)
    if !nums.Length {
        hint := gChkFilter.Value ? "`n`nถ้าเปิดตัวกรองอยู่ ลองปลดติ๊ก หรือตรวจว่ารูปแบบเป็น AA123456789TH" : ""
        MsgBox("ยังไม่มีเลขที่จะส่ง" . hint, APP_TITLE, "Icon!")
        gEdit.Focus()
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

    gEditDelay.Value := String(delayMs)
    gEditCountdown.Value := String(countdownSec)
    SaveSettings(delayMs, countdownSec, gChkFilter.Value ? 1 : 0)

    gPaused := false
    gStop := false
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
    total := nums.Length
    sent := 0

    try {
        ShowRunOverlay()

        ; Countdown: gives the user time to click the scan box in the browser.
        remaining := countdownSec * 1000
        last := A_TickCount
        pausedShown := false
        while (remaining > 0 && !gStop) {
            if gPaused {
                if !pausedShown {
                    SetOverlay("พักชั่วคราว", "กด F8 เพื่อทำต่อ  |  F9 เพื่อหยุด")
                    pausedShown := true
                }
                Sleep(40)
                last := A_TickCount
                continue
            }
            pausedShown := false
            sec := Ceil(remaining / 1000)
            SetOverlay("เริ่มในอีก " . sec . " วินาที", "คลิกช่องสแกนเลขในเว็บ  |  F9 หยุด")
            Sleep(40)
            now := A_TickCount
            remaining -= now - last
            last := now
        }

        idx := 1
        while (idx <= total && !gStop) {
            while (gPaused && !gStop) {
                SetOverlay("พักที่ " . (idx - 1) . " / " . total, "กด F8 เพื่อทำต่อ  |  F9 เพื่อหยุด")
                Sleep(40)
            }
            if gStop
                break

            num := nums[idx]
            curTitle := "กำลังส่ง " . idx . " / " . total
            curSub := num . "  |  F8 พัก  |  F9 หยุด"
            SetOverlay(curTitle, curSub)

            TypeText(num)
            sent := idx
            idx += 1

            ; Wait after every item (including the last) so the page can catch up.
            wait := delayMs
            last := A_TickCount
            pausedShown := false
            while (wait > 0 && !gStop) {
                if gPaused {
                    if !pausedShown {
                        SetOverlay("พักที่ " . sent . " / " . total, "กด F8 เพื่อทำต่อ  |  F9 เพื่อหยุด")
                        pausedShown := true
                    }
                    Sleep(40)
                    last := A_TickCount
                    continue
                }
                if pausedShown {
                    pausedShown := false
                    SetOverlay(curTitle, curSub)
                }
                Sleep(25)
                now := A_TickCount
                wait -= now - last
                last := now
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
        gMain.Show()
        WinActivate("ahk_id " . gMain.Hwnd)

        if (errorText != "") {
            SetStatus("ส่งคีย์ไม่สำเร็จ - " . errorText)
            SoundBeep(400, 300)
            MsgBox("ส่งคีย์ไม่สำเร็จ: " . errorText . "`n`nถ้าเบราว์เซอร์ถูกเปิดแบบ Run as administrator อยู่ ให้ปิดแล้วเปิดใหม่ตามปกติ (ไม่ต้องรันโปรแกรมนี้เป็นผู้ดูแลระบบ)", APP_TITLE, "Icon!")
        } else if gStop {
            SetStatus("หยุดแล้ว - ส่งไปแล้ว " . sent . " จาก " . total . " เลข (เลขในช่องด้านบนยังอยู่ครบ)")
            SoundBeep(500, 160)
        } else {
            SetStatus("เสร็จแล้ว - ส่งครบ " . total . " เลข")
            SoundBeep(1300, 150)
        }
    }
}

OnPauseHotkey(*) {
    global gRunning, gPaused
    if gRunning
        gPaused := !gPaused
}

OnStopHotkey(*) {
    global gRunning, gStop
    if gRunning
        gStop := true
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
