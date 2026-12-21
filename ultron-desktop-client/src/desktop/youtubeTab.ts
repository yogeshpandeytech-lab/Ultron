/**
 * Reuse the YouTube tab that is already open instead of opening another one.
 *
 * The PowerShell below drives the user's own Chrome / Edge / Brave through UI Automation and prints one word:
 *   NONE     no YouTube tab is open (nothing was touched)
 *   NOFOCUS  the address bar could not be confirmed as focused, so no key was pressed
 *   SHOWN    the open tab was brought forward and left as it was
 *   SEARCHED the open tab went to the requested page
 *   PLAYING  the first video of the results is now open in that tab
 *   NOPLAY   the results are showing, but no video could be started
 *   PAUSED   the video is open, but Windows reports that it is not playing
 */

export type TabResult = "NONE" | "NOFOCUS" | "SHOWN" | "SEARCHED" | "PLAYING" | "NOPLAY" | "PAUSED";

export interface YouTubeTarget {
  url: string;
  /** The home page only needs the tab to be shown: navigating would stop what is playing. */
  home: boolean;
  isSearch: boolean;
}

export function youTubeTarget(url: string): YouTubeTarget | null {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (!/^(www\.|m\.)?youtube\.com$/i.test(parsed.hostname)) return null;
  return {
    url: parsed.href,
    home: parsed.pathname === "/" && !parsed.search,
    isSearch: parsed.pathname === "/results" && parsed.searchParams.has("search_query"),
  };
}

/**
 * `urlExpr` is a PowerShell expression for the URL (see psText), so the URL is never pasted into the script.
 * `alreadyOpened` is for the first visit: the browser has just opened the results, only the video is left to start.
 */
export function buildYouTubeTabScript(
  urlExpr: string,
  opts: { home: boolean; play: boolean; alreadyOpened?: boolean },
): string {
  const flag = (b: boolean) => (b ? "$true" : "$false");
  return `
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms
$url=${urlExpr}
$goHome=${flag(opts.home)}; $play=${flag(opts.play)}; $opened=${flag(!!opts.alreadyOpened)}
$AE=[System.Windows.Automation.AutomationElement]
function ofType($t){ New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty,$t) }
$tabCond=ofType ([System.Windows.Automation.ControlType]::TabItem)
$editCond=ofType ([System.Windows.Automation.ControlType]::Edit)
$linkCond=ofType ([System.Windows.Automation.ControlType]::Hyperlink)
function valueOf($el){ try { $el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value } catch { '' } }
function browsers {
  foreach($w in $AE::RootElement.FindAll('Children',[System.Windows.Automation.Condition]::TrueCondition)){
    $p=Get-Process -Id $w.Current.ProcessId -ErrorAction SilentlyContinue
    if($p.ProcessName -in 'chrome','msedge','brave' -and $w.Current.Name -notmatch 'Incognito|InPrivate|Private'){ $w }
  }
}
function addressBar($w){
  $e=$w.FindFirst('Descendants',$editCond)
  if($e -and $e.Current.Name -match 'Address|search bar'){ $e }
}
function inFront($w){
  try { $v=$w.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern)
    if($v.Current.WindowVisualState -eq 'Minimized'){ $v.SetWindowVisualState('Normal') } } catch {}
  try { $w.SetFocus() } catch {}
}
function focusIsOn($w,$bar){
  $f=$AE::FocusedElement
  if($f.Current.Name -ne $bar.Current.Name){ return $false }
  $walk=[System.Windows.Automation.TreeWalker]::ControlViewWalker
  while($f -and $f.Current.ControlType -ne [System.Windows.Automation.ControlType]::Window){ $f=$walk.GetParent($f) }
  return ($f -and $f.Current.NativeWindowHandle -eq $w.Current.NativeWindowHandle)
}

# The address alone does not show that sound is playing, so ask Windows' media controls.
function confirmPlaying {
  try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation\`1' })[0]
    function waitOp($op,$type){ $task=$asTask.MakeGenericMethod($type).Invoke($null,@($op)); [void]$task.Wait(4000); $task.Result }
    $managerType=[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
    $manager=waitOp ($managerType::RequestAsync()) $managerType
    for($try=0; $try -lt 8; $try++){
      Start-Sleep -Milliseconds 700
      $media=@($manager.GetSessions() | Where-Object { $_.SourceAppUserModelId -match 'chrome|edge|brave' })
      if($media | Where-Object { "$($_.GetPlaybackInfo().PlaybackStatus)" -eq 'Playing' }){ 'PLAYING'; return }
      if($try -eq 3 -and $media.Count -eq 1){ [void](waitOp ($media[0].TryPlayAsync()) ([bool])) }
    }
    if($media.Count){ 'PAUSED' } else { 'PLAYING' }
  } catch { 'PLAYING' }
}

$win=$null
if($opened){
  for($i=0; $i -lt 30 -and -not $win; $i++){
    foreach($w in browsers){ $bar=addressBar $w; if($bar -and (valueOf $bar) -match 'youtube\\.com/results\\?search_query='){ $win=$w; break } }
    if(-not $win){ Start-Sleep -Milliseconds 300 }
  }
  if(-not $win){ 'NOPLAY'; return }
} else {
  $best=$null
  foreach($w in browsers){
    foreach($t in $w.FindAll('Descendants',$tabCond)){
      $n=$t.Current.Name
      if($n -notmatch '(^|- |\\) )YouTube($| - )'){ continue }
      if(-not $best -or $n -match 'Audio playing'){ $win=$w; $best=$t }
      if($n -match 'Audio playing'){ break }
    }
  }
  if(-not $best){ 'NONE'; return }
  inFront $win
  $best.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
  if($goHome){ 'SHOWN'; return }
  Start-Sleep -Milliseconds 300
  $bar=addressBar $win
  if(-not $bar){ 'NOFOCUS'; return }
  $bar.SetFocus(); Start-Sleep -Milliseconds 150
  $bar.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($url)
  Start-Sleep -Milliseconds 150
  if(-not (focusIsOn $win $bar)){ 'NOFOCUS'; return }
  [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
  if(-not $play){ 'SEARCHED'; return }
}

$deadline=(Get-Date).AddSeconds(25)
$video=$null
while(-not $video -and (Get-Date) -lt $deadline){
  Start-Sleep -Milliseconds 500
  $bar=addressBar $win
  if(-not $bar -or (valueOf $bar) -notmatch '/results\\?search_query='){ continue }
  foreach($l in $win.FindAll('Descendants',$linkCond)){
    $n=$l.Current.Name
    if($n.Length -gt 8 -and $n -notmatch 'Sponsored' -and (valueOf $l) -match 'youtube\\.com/watch\\?v='){ $video=$l; break }
  }
}
if(-not $video){ 'NOPLAY'; return }
$video.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
while((Get-Date) -lt $deadline.AddSeconds(10)){
  Start-Sleep -Milliseconds 400
  $bar=addressBar $win
  if($bar -and (valueOf $bar) -match '/watch\\?v='){ confirmPlaying; return }
}
'NOPLAY'
`.trim();
}

export function parseTabResult(output: string | null): TabResult {
  const word = (output ?? "").trim().split(/\r?\n/).pop()?.trim();
  const known: TabResult[] = ["NONE", "NOFOCUS", "SHOWN", "SEARCHED", "PLAYING", "NOPLAY", "PAUSED"];
  return known.find((k) => k === word) ?? "NONE";
}

/** What to tell the user. It never says a video is playing unless that was seen. */
export function describeTabResult(result: TabResult, url: string): string {
  switch (result) {
    case "SHOWN":
      return "Switched to the YouTube tab that was already open";
    case "SEARCHED":
      return `Opened ${url} in the YouTube tab that was already open`;
    case "PLAYING":
      return "Started the first matching video in the YouTube tab";
    case "PAUSED":
      return "Opened the video, but Windows shows it is not playing";
    case "NOPLAY":
      return "Showed the YouTube search results, but could not start a video";
    default:
      return `Opened ${url}`;
  }
}
