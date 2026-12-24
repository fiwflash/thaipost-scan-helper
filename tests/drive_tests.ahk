#Requires AutoHotkey v2.0
#SingleInstance Force

; Integration test driver for ThaiPost_ScanHelper.exe
; Run by tests\run_all.ps1:
;   AutoHotkey64.exe tests\drive_tests.ahk <exePath> <scanLogPath> <resultPath>

SetTitleMatchMode(2)
global MAIN_TITLE := "ตัวช่วยสแกนเลขพัสดุ Thailand Post"
global GUIDE_TITLE := "วิธีใช้ และ Prompt Gemini"
global BROWSER_TITLE := "SCAN TEST PAGE"
global REG_KEY := "HKCU\Software\PUSScanHelper"
global gExe := ""
global gScanLog := ""
global gResultPath := ""
global gTestsDir := ""
global gResults := []
global gOldClipboard := ""

Main()

Main() {
    global gExe, gScanLog, gResultPath, gTestsDir, gOldClipboard
    gExe := A_Args[1]
    gScanLog := A_Args[2]
    gResultPath := A_Args[3]
    gTestsDir := A_ScriptDir
    gOldClipboard := A_Clipboard

    browserHwnd := WinWait(BROWSER_TITLE, , 25)
    if !browserHwnd {
        AddResult(false, "browser test page is available", "window '" . BROWSER_TITLE . "' not found")
        Finish(1)
        return
    }
    Sleep(900)
    WinSetAlwaysOnTop(1, "ahk_id " . browserHwnd)
    EnsureBrowserActive(browserHwnd)

    try {
        TestParserAndPrompt()
        TestTyping(browserHwnd)
        TestPauseResume(browserHwnd)
        TestStop(browserHwnd)
    } catch Error as err {
        AddResult(false, "driver exception", err.Message . " @ " . err.File . ":" . err.Line)
    } finally {
        Cleanup()
    }

    failures := 0
    for r in gResults {
        if SubStr(r, 1, 4) = "FAIL"
            failures += 1
    }
    Finish(failures ? 1 : 0)
}

Finish(code) {
    global gResultPath, gResults, gTestsDir
    text := ""
    for r in gResults
        text .= r . "`n"
    try FileAppend(text, gResultPath, "UTF-8-RAW")
    ExitApp(code)
}

AddResult(ok, name, detail := "") {
    global gResults
    line := (ok ? "PASS" : "FAIL") . " | " . name . (detail != "" ? " | " . detail : "")
    gResults.Push(line)
}

Cleanup() {
    global gOldClipboard, MAIN_TITLE, REG_KEY
    try {
        if WinExist(MAIN_TITLE) {
            WinClose(MAIN_TITLE)
            WinWaitClose(MAIN_TITLE, , 2)
        }
    }
    try {
        ProcessClose("ThaiPost_ScanHelper.exe")
    }
    try RegDelete(REG_KEY)
    try A_Clipboard := gOldClipboard
    try FileDelete(A_ScriptDir . "\tmp_filter_off.txt")
    try FileDelete(A_ScriptDir . "\tmp_filter_on.txt")
    try FileDelete(A_ScriptDir . "\tmp_scan.txt")
}

; ------------------------------------------------------------------
; Test 1: file loading, count, prompt copy, guide window, filter mode
; ------------------------------------------------------------------
TestParserAndPrompt() {
    global MAIN_TITLE, GUIDE_TITLE, gOldClipboard, REG_KEY

    fileOff := A_ScriptDir . "\tmp_filter_off.txt"
    fileOn := A_ScriptDir . "\tmp_filter_on.txt"

    WriteTestFile(fileOff, "EX123456789TH`r`n`r`n   `r`n  EE987654321TH  `r`n`t`r`nRR111222333TH`r`n")

    ; --- Filter OFF ---
    SetAppSettings(1000, 3, 0)
    LaunchExe(fileOff)
    countText := GetControlTextByClass("Edit1", MAIN_TITLE)
    ; (value of Edit1 is asserted; the count label is checked below)
    AddResult(InStr(countText, "EE987654321TH") > 0, "CLI file is loaded into the input box", "edit length=" . StrLen(countText))
    label := GetLabelByNeedle("Static", "พร้อมส่ง", MAIN_TITLE)
    AddResult(label = "พร้อมส่ง 3 เลข", "filter OFF counts 3 non-empty lines", "got: " . label)

    A_Clipboard := ""
    ClickButton("คัดลอก Prompt Gemini", MAIN_TITLE)
    ClipWait(2)
    prompt := A_Clipboard
    AddResult(InStr(prompt, "คุณคือตัวกรองข้อมูลสำหรับระบบไปรษณีย์ไทย") > 0, "copy button copies Gemini prompt", "length=" . StrLen(prompt))
    AddResult(InStr(prompt, "ห้ามปฏิเสธ") > 0, "prompt keeps incomplete numbers", "")
    AddResult(InStr(prompt, "หนึ่งเลขต่อหนึ่งบรรทัด") > 0, "prompt asks for one number per line", "")
    AddResult(SubStr(prompt, -1) = "`n", "prompt ends with newline for appending OCR text", "")
    AddResult(!InStr(prompt, "ไม่พบเลขพัสดุที่สมบูรณ์"), "prompt has no 'not found' refusal clause", "")

    ClickButton("วิธีใช้", MAIN_TITLE)
    gHwnd := WinWait(GUIDE_TITLE, , 2)
    if !gHwnd {
        ; Retry once in case the first click arrived while the app was still busy.
        Sleep(300)
        ClickButton("วิธีใช้", MAIN_TITLE)
        gHwnd := WinWait(GUIDE_TITLE, , 3)
        if gHwnd
            AddResult(true, "guide window opens (second click)", "")
        else
            AddResult(false, "guide window opens", "visible windows: " . ListWindowTitles())
    } else {
        AddResult(true, "guide window opens", "")
    }
    if gHwnd {
        Sleep(250)
        guideEdit := GetControlByNeedle("Edit", "Prompt สำหรับ Gemini", "ahk_id " . gHwnd)
        AddResult(guideEdit != "", "guide window contains prompt text", guideEdit)
        WinClose("ahk_id " . gHwnd)
        AddResult(WaitWinGone(gHwnd, 2500), "guide window closes with its X button", "")
    }

    ; Delete the key, then close the app and check that settings are written back.
    try RegDelete(REG_KEY)
    CloseMain()
    savedDelay := -1, savedCountdown := -1, savedFilter := -1
    try {
        savedDelay := RegRead(REG_KEY, "DelayMs", -1)
        savedCountdown := RegRead(REG_KEY, "CountdownSec", -1)
        savedFilter := RegRead(REG_KEY, "FilterOnly", -1)
    }
    AddResult(savedDelay = 1000 && savedCountdown = 3 && savedFilter = 0, "settings are saved to Registry on exit", Format("delay={} countdown={} filter={}", savedDelay, savedCountdown, savedFilter))
    A_Clipboard := gOldClipboard

    ; --- Filter ON ---
    textOn := Chr(0xFEFF) . "รายงานประจำวัน`r`n"
        . "1. EX123456789TH สำเร็จ`r`n"
        . "2,EE987654321TH,พิเศษ`r`n"
        . "AA123456789THBB ไม่ใช่`r`n"
        . "ex123456789th`r`n"
        . "EX123456789TH ซ้ำ`r`n"
        . "XEX123456789TH`r`n"
        . "   `r`n"
        . Chr(0x00A0) . " RR111222333TH " . Chr(0x200B) . "`r`n"
    WriteTestFile(fileOn, textOn)

    SetAppSettings(1000, 3, 1)
    LaunchExe(fileOn)
    label := GetLabelByNeedle("Static", "พร้อมส่ง", MAIN_TITLE)
    AddResult(label = "พร้อมส่ง 5 เลข", "filter ON extracts 5 matching numbers (dedupe/lowercase/boundaries)", "got: " . label)
    CloseMain()
}

; ------------------------------------------------------------------
; Test 2: real browser page, Unicode typing + Enter, delay, completion
; ------------------------------------------------------------------
TestTyping(browserHwnd) {
    global MAIN_TITLE, gScanLog

    numbers := ["EX123456789TH", "EE987654321TH", "RR111222333TH", "AA444555666TH"]
    file := A_ScriptDir . "\tmp_scan.txt"
    WriteTestFile(file, JoinArray(numbers, "`r`n") . "`r`n")
    SetAppSettings(300, 2, 0)
    TruncateLog()

    LaunchExe(file)
    ClickButton("เริ่มทำงาน", MAIN_TITLE)
    Sleep(200)
    active := EnsureBrowserActive(browserHwnd)
    AddResult(active, "test browser is foreground before typing starts", "")
    Sleep(150)
    overlaySeen := (WinExist("PUSScanOverlay") != 0)
    Sleep(300)
    if !overlaySeen
        overlaySeen := (WinExist("PUSScanOverlay") != 0)
    mainHiddenDuringRun := !WinExist(MAIN_TITLE)

    scans := WaitForScans(4, 9000)
    AddResult(scans.Length >= 4, "types 4 numbers + Enter into real browser page", "received " . scans.Length)
    AddResult(overlaySeen, "progress overlay is visible while running", "")
    AddResult(mainHiddenDuringRun, "main window hides while running", "")

    hwndBack := WinWait(MAIN_TITLE, , 5)
    AddResult(hwndBack != 0, "main window returns after finishing", "")
    Sleep(250)
    scans := ReadScans()
    AddResult(scans.Length = 4, "exactly 4 scans received (no extras)", "received " . scans.Length)

    vals := []
    for s in scans
        vals.Push(s.value)
    got := JoinArray(vals, "|")
    AddResult(got = JoinArray(numbers, "|"), "browser received exact values in exact order", got)

    if (scans.Length >= 2) {
        minGap := 9999.0, maxGap := 0.0, sumGap := 0.0
        Loop scans.Length - 1 {
            gap := scans[A_Index + 1].t - scans[A_Index].t
            minGap := Min(minGap, gap)
            maxGap := Max(maxGap, gap)
            sumGap += gap
        }
        avgGap := sumGap / (scans.Length - 1)
        AddResult(minGap >= 0.22 && maxGap <= 1.0, "300 ms delay is respected between scans", Format("min={:.3f}s avg={:.3f}s max={:.3f}s", minGap, avgGap, maxGap))
    }

    label := GetLabelByNeedle("Static", "เสร็จแล้ว", MAIN_TITLE)
    AddResult(label != "", "completion status is shown", label)
    CloseMain()
}

; ------------------------------------------------------------------
; Test 3: F8 pauses and resumes, then completes
; ------------------------------------------------------------------
TestPauseResume(browserHwnd) {
    global MAIN_TITLE, gScanLog

    numbers := []
    Loop 6
        numbers.Push("EX10000000" . A_Index . "TH")
    file := A_ScriptDir . "\tmp_scan.txt"
    WriteTestFile(file, JoinArray(numbers, "`r`n") . "`r`n")
    SetAppSettings(550, 1, 0)
    TruncateLog()

    LaunchExe(file)
    ClickButton("เริ่มทำงาน", MAIN_TITLE)
    Sleep(200)
    active := EnsureBrowserActive(browserHwnd)
    if !active
        AddResult(false, "test browser is foreground before pause test", "")
    Sleep(100)

    scans := WaitForScans(2, 7000)
    AddResult(scans.Length >= 2, "scans start before pause test", "received " . scans.Length)
    Send("{F8}")

    Sleep(300)
    c1 := ReadScans().Length
    Sleep(1200)
    c2 := ReadScans().Length
    AddResult(c2 = c1 && c2 < 6, "F8 pauses the loop (no new scans while paused)", "count after settle=" . c1 . ", after 1.2s=" . c2)

    Send("{F8}")
    Sleep(120)
    scansFinal := WaitForScans(6, 9000)
    AddResult(scansFinal.Length = 6, "F8 resumes and all 6 numbers are sent", "received " . scansFinal.Length)

    hwndBack := WinWait(MAIN_TITLE, , 5)
    AddResult(hwndBack != 0, "main window returns after resume completes", "")
    Sleep(200)
    vals := []
    for s in ReadScans()
        vals.Push(s.value)
    AddResult(JoinArray(vals, "|") = JoinArray(numbers, "|"), "pause/resume preserves order and completeness", JoinArray(vals, ","))
    CloseMain()
}

; ------------------------------------------------------------------
; Test 4: F9 stops before the end and keeps remaining work un-sent
; ------------------------------------------------------------------
TestStop(browserHwnd) {
    global MAIN_TITLE, gScanLog

    numbers := []
    Loop 8
        numbers.Push("EX20000000" . A_Index . "TH")
    file := A_ScriptDir . "\tmp_scan.txt"
    WriteTestFile(file, JoinArray(numbers, "`r`n") . "`r`n")
    SetAppSettings(550, 1, 0)
    TruncateLog()

    LaunchExe(file)
    ClickButton("เริ่มทำงาน", MAIN_TITLE)
    Sleep(200)
    active := EnsureBrowserActive(browserHwnd)
    if !active
        AddResult(false, "test browser is foreground before stop test", "")
    Sleep(100)

    scans := WaitForScans(2, 7000)
    AddResult(scans.Length >= 2, "scans start before stop test", "received " . scans.Length)
    Send("{F9}")

    hwndBack := WinWait(MAIN_TITLE, , 4)
    AddResult(hwndBack != 0, "F9 restores the main window immediately", "")
    Sleep(200)
    label := GetLabelByNeedle("Static", "หยุดแล้ว", MAIN_TITLE)
    AddResult(label != "", "stopped status is shown", label)

    Sleep(900)
    counts1 := ReadScans().Length
    AddResult(counts1 >= 2 && counts1 < 8, "F9 stops before all 8 numbers are sent", "sent " . counts1 . "/8")
    Sleep(700)
    counts2 := ReadScans().Length
    AddResult(counts2 = counts1, "nothing is typed after F9 stop", "before=" . counts1 . ", after=" . counts2)
    CloseMain()
}

; ------------------------------------------------------------------
; Helpers
; ------------------------------------------------------------------
WriteTestFile(path, text) {
    if FileExist(path)
        FileDelete(path)
    f := FileOpen(path, "w", "UTF-8-RAW")
    f.Write(text)
    f.Close()
}

SetAppSettings(delay, countdown, filter) {
    global REG_KEY
    RegWrite(delay, "REG_DWORD", REG_KEY, "DelayMs")
    RegWrite(countdown, "REG_DWORD", REG_KEY, "CountdownSec")
    RegWrite(filter, "REG_DWORD", REG_KEY, "FilterOnly")
}

LaunchExe(inputPath) {
    global gExe, MAIN_TITLE
    Run('"' . gExe . '" "' . inputPath . '"')
    hwnd := WinWait(MAIN_TITLE, , 10)
    Sleep(350)
    return hwnd
}

CloseMain() {
    global MAIN_TITLE
    if WinExist(MAIN_TITLE) {
        WinClose(MAIN_TITLE)
        if !WinWaitClose(MAIN_TITLE, , 3) {
            AddResult(false, "main window closes when asked", "")
            ProcessClose("ThaiPost_ScanHelper.exe")
        }
    }
}

ClickButton(needle, winTitle) {
    ctrl := GetControlByNeedle("Button", needle, winTitle)
    if (ctrl = "")
        throw Error("Button not found: " . needle)
    WinActivate(winTitle)
    Sleep(100)
    ControlClick(ctrl, winTitle)
    Sleep(60)
}

GetControlByNeedle(classPrefix, needle, winTitle) {
    for ctrl in WinGetControls(winTitle) {
        if (SubStr(ctrl, 1, StrLen(classPrefix)) != classPrefix)
            continue
        txt := ""
        try txt := ControlGetText(ctrl, winTitle)
        if InStr(txt, needle)
            return ctrl
    }
    return ""
}

GetLabelByNeedle(classPrefix, needle, winTitle) {
    ctrl := GetControlByNeedle(classPrefix, needle, winTitle)
    if (ctrl = "")
        return ""
    return ControlGetText(ctrl, winTitle)
}

GetControlTextByClass(ctrl, winTitle) {
    try return ControlGetText(ctrl, winTitle)
    return ""
}

WaitWinGone(hwnd, timeoutMs) {
    start := A_TickCount
    Loop {
        if !WinExist("ahk_id " . hwnd)
            return true
        if (A_TickCount - start > timeoutMs)
            return false
        Sleep(50)
    }
}

TruncateLog() {
    global gScanLog
    try {
        if FileExist(gScanLog)
            FileDelete(gScanLog)
    }
}

ReadScans() {
    global gScanLog
    scans := []
    if !FileExist(gScanLog)
        return scans
    text := ""
    try text := FileRead(gScanLog, "UTF-8")
    if (text = "")
        return scans
    text := StrReplace(text, "`r", "")
    for line in StrSplit(text, "`n") {
        if (Trim(line) = "")
            continue
        parts := StrSplit(line, "`t")
        if (parts.Length >= 2) {
            try scans.Push({t: Float(parts[1]), value: parts[2]})
        }
    }
    return scans
}

WaitForScans(target, timeoutMs) {
    start := A_TickCount
    Loop {
        scans := ReadScans()
        if (scans.Length >= target)
            return scans
        if (A_TickCount - start >= timeoutMs)
            return scans
        Sleep(40)
    }
}

EnsureBrowserActive(hwnd) {
    Loop 6 {
        if WinActive("ahk_id " . hwnd)
            return true
        WinActivate("ahk_id " . hwnd)
        Sleep(150)
    }
    if WinActive("ahk_id " . hwnd)
        return true
    ; Last resort: click the browser's title bar, like a person would.
    try {
        WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " . hwnd)
        Click(wx + ww // 2, wy + 12)
        Sleep(200)
    }
    return WinActive("ahk_id " . hwnd) ? true : false
}

ListWindowTitles() {
    s := ""
    for h in WinGetList() {
        t := ""
        try t := WinGetTitle("ahk_id " . h)
        if (t != "")
            s .= "[" . t . "] "
    }
    return s
}

JoinArray(arr, sep) {
    out := ""
    for i, v in arr
        out .= (i > 1 ? sep : "") . v
    return out
}
