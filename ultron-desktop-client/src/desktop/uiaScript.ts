/**
 * PowerShell that dumps the interactive controls of the visible top-level windows via
 * Microsoft UI Automation. It runs through the existing `safe_shell_exec` Tauri command
 * (so no extra Rust is needed) and prints ONE line of JSON:
 *   { sw, sh, fg, ms, els: [{ n, t, x, y, w, h, e, a }] }
 *
 * Constraints that shaped the script:
 *  - `safe_shell_exec` rejects commands containing words like "del ", "format ", "iex ", so none appear here.
 *  - It is passed as one -Command argument, so it avoids double quotes and newlines.
 *  - powershell.exe is DPI-unaware: rectangles are in logical pixels, so `sw`/`sh` (the primary screen
 *    size in the same space) let the frontend rescale to physical pixels.
 */
export const MAX_ELEMENTS = 120;
const BUDGET_MS = 5000;

const lines = [
  "$ErrorActionPreference='SilentlyContinue'",
  "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8",
  "Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms",
  "$cs='using System;using System.Runtime.InteropServices;[StructLayout(LayoutKind.Sequential)]public struct RECT{public int L,T,R,B;}[StructLayout(LayoutKind.Sequential)]public struct TITLEBARINFOEX{public uint cbSize;public RECT rcTitleBar;[MarshalAs(UnmanagedType.ByValArray,SizeConst=6)]public uint[] rgstate;[MarshalAs(UnmanagedType.ByValArray,SizeConst=6)]public RECT[] rgrect;}public class U32TB{[DllImport('+[char]34+'user32.dll'+[char]34+')]public static extern IntPtr SendMessageTimeout(IntPtr h,uint m,IntPtr w,ref TITLEBARINFOEX l,uint f,uint t,out IntPtr r);}';Add-Type -TypeDefinition $cs",
  "$sw0=[System.Diagnostics.Stopwatch]::StartNew()",
  "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds",
  "$AE=[System.Windows.Automation.AutomationElement]",
  "$CT=[System.Windows.Automation.ControlType]",
  "$TS=[System.Windows.Automation.TreeScope]",
  "$types=@($CT::Button,$CT::Edit,$CT::Document,$CT::CheckBox,$CT::RadioButton,$CT::ComboBox,$CT::ListItem,$CT::DataItem,$CT::MenuItem,$CT::MenuBar,$CT::Menu,$CT::TabItem,$CT::Hyperlink,$CT::SplitButton,$CT::TreeItem,$CT::ToolBar)",
  "$conds=@();foreach($t in $types){$conds+=New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty,$t)}",
  "$or=New-Object System.Windows.Automation.OrCondition(([System.Windows.Automation.Condition[]]$conds))",
  "$root=$AE::RootElement",
  "$fg='';$fgProc='';$fgWin=$null",
  "try{$p=$AE::FocusedElement;$w=[System.Windows.Automation.TreeWalker]::ControlViewWalker;while($p -ne $null){$par=$w.GetParent($p);if($par -eq $null -or $par.Equals($root)){break};$p=$par};if($p -ne $null -and -not $p.Equals($root)){$fgWin=$p;$fg=$p.Current.Name}}catch{}",
  "$wins=$root.FindAll($TS::Children,[System.Windows.Automation.Condition]::TrueCondition)",
  "if($fgWin -eq $null){foreach($w0 in $wins){$cl=$w0.Current.ClassName;$nm0=$w0.Current.Name;if($cl -ne 'Shell_TrayWnd' -and $nm0 -ne 'Taskbar' -and $cl -ne 'Progman' -and $cl -ne 'WorkerW' -and -not $w0.Current.IsOffscreen){$fgWin=$w0;$fg=$nm0;break}}}",
  "$orderedWins=New-Object System.Collections.ArrayList",
  "if($fgWin -ne $null){[void]$orderedWins.Add($fgWin);$fgPid=$fgWin.Current.ProcessId;try{$fgProc=(Get-Process -Id $fgPid -ErrorAction SilentlyContinue).ProcessName}catch{};foreach($w0 in $wins){if($w0.Equals($fgWin)){continue};$wc0=$w0.Current;if($wc0.ProcessId -eq $fgPid -and -not $wc0.IsOffscreen -and ($wc0.ClassName -eq '#32768' -or $wc0.ClassName -like '*Popup*' -or $wc0.ClassName -like '*DropDown*')){[void]$orderedWins.Add($w0);if($orderedWins.Count -ge 3){break}}}}",
  "foreach($w0 in $wins){$cl=$w0.Current.ClassName;$nm0=$w0.Current.Name;if($cl -eq 'Shell_TrayWnd' -or $nm0 -eq 'Taskbar'){if($fgWin -eq $null -or -not $w0.Equals($fgWin)){[void]$orderedWins.Add($w0)};break}}",
  "$list=New-Object System.Collections.ArrayList",
  `$i=0;foreach($win in $orderedWins){if($sw0.ElapsedMilliseconds -gt ${BUDGET_MS} -or $list.Count -ge ${MAX_ELEMENTS}){break};$i++;if($i -gt 6){break}`,
  "$wc=$win.Current;if($wc.IsOffscreen){continue};$wr=$wc.BoundingRectangle;if($wr.Width -lt 20 -or $wr.Height -lt 20 -or $wr.Right -le 0 -or $wr.Bottom -le 0){continue};if($wc.Name -like 'NEXUS*'){continue}",
  "$isTb=($wc.ClassName -eq 'Shell_TrayWnd' -or $wc.Name -eq 'Taskbar')",
  "$wnm=if($isTb){'Taskbar'}else{[string]$wc.Name};if($wnm.Length -gt 40){$wnm=$wnm.Substring(0,40)}",
  "$capAdded=0;if(-not $isTb -and $wc.NativeWindowHandle -ne 0){$tbInfo=New-Object TITLEBARINFOEX;$tbInfo.cbSize=[Runtime.InteropServices.Marshal]::SizeOf($tbInfo);$resPtr=[IntPtr]::Zero;$ok=[U32TB]::SendMessageTimeout([IntPtr]$wc.NativeWindowHandle,0x033F,[IntPtr]::Zero,[ref]$tbInfo,2,150,[ref]$resPtr);if($ok -ne [IntPtr]::Zero){foreach($pair in @(@(2,'Minimize'),@(3,'Maximize'),@(5,'Close'))){$idx=$pair[0];$lbl=$pair[1];$rr=$tbInfo.rgrect[$idx];$rw=$rr.R-$rr.L;$rh=$rr.B-$rr.T;if(($tbInfo.rgstate[$idx] -band 0x8000) -eq 0 -and $rw -ge 8 -and $rh -ge 8 -and $rr.R -gt 0 -and $rr.B -gt 0){[void]$list.Add(@{n=$lbl;t='Button';x=[int]$rr.L;y=[int]$rr.T;w=[int]$rw;h=[int]$rh;e=$true;a=$lbl;wnd=$wnm;pwd=$false});$capAdded++}}}}",
  `$maxPerWin=if($isTb){40}else{100}`,
  `$allEls=$win.FindAll($TS::Descendants,$or);if(-not $isTb -and $capAdded -eq 0){foreach($el in $allEls){if($list.Count -ge ${MAX_ELEMENTS}){break};$c=$el.Current;if($c.IsOffscreen){continue};$cn=[string]$c.Name;if($cn -match '^(Minimize|Maximize|Restore|Close)$'){$r=$c.BoundingRectangle;if($r.Width -ge 8 -and $r.Height -ge 8 -and -not $r.IsEmpty){[void]$list.Add(@{n=$cn;t='Button';x=[int]$r.X;y=[int]$r.Y;w=[int]$r.Width;h=[int]$r.Height;e=[bool]$c.IsEnabled;a=[string]$c.AutomationId;wnd=$wnm;pwd=$false})}}}}`,
  `$n=0;foreach($el in $allEls){if($n -ge $maxPerWin -or $list.Count -ge ${MAX_ELEMENTS} -or $sw0.ElapsedMilliseconds -gt ${BUDGET_MS}){break};$c=$el.Current;if($c.IsOffscreen){continue};$r=$c.BoundingRectangle;if($r.Width -lt 4 -or $r.Height -lt 4 -or $r.IsEmpty){continue}`,
  "$isPwd=[bool]$c.IsPassword;$nm=if($isPwd){'[REDACTED_PASSWORD]'}else{[string]$c.Name};if($nm.Length -gt 60){$nm=$nm.Substring(0,60)};$au=[string]$c.AutomationId;if($au.Length -gt 30){$au=$au.Substring(0,30)}",
  "[void]$list.Add(@{n=$nm;t=($c.ControlType.ProgrammaticName -replace 'ControlType.','');x=[int]$r.X;y=[int]$r.Y;w=[int]$r.Width;h=[int]$r.Height;e=[bool]$c.IsEnabled;a=$au;wnd=$wnm;pwd=$isPwd});$n++}}",
  "@{sw=[int]$b.Width;sh=[int]$b.Height;fg=[string]$fg;proc=[string]$fgProc;ms=[int]$sw0.ElapsedMilliseconds;els=@($list)}|ConvertTo-Json -Compress -Depth 4",
];

// Statements (including the two foreach bodies, which span several entries) are joined into one line.
export const UIA_SCRIPT: string = lines.join(";");

/** Words the Rust `safe_shell_exec` policy rejects (lower-case substring match). */
export const FORBIDDEN_TOKENS = [
  "remove-item", "rmdir", "del ", "erase ", "format ", "stop-computer", "restart-computer",
  "shutdown", "set-executionpolicy", "net user", "diskpart", "reg delete", "invoke-expression", "iex ",
];
