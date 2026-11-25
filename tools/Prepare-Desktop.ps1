#requires -Version 7.0
param(
    [Parameter(Mandatory)][string]$Destination,
    [string]$Editor = 'C:/Program Files/Unity/Hub/Editor/6000.5.2f1/Editor/Unity.exe',
    [string]$Server = 'http://127.0.0.1:8000'
)
$ErrorActionPreference = 'Stop'
$source = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (!(Test-Path -LiteralPath $Editor -PathType Leaf)) { throw "Missing Unity Editor: $Editor" }
if (Test-Path -LiteralPath $Destination) { throw 'Choose a new destination for the disposable desktop checkout.' }
$url = [Uri]$Server
if (!$url.IsAbsoluteUri -or $url.Scheme -notin @('http','https')) { throw 'Expected an HTTP or HTTPS server URL.' }
git clone --local -- "$source" "$Destination"
if ($LASTEXITCODE) { throw 'Clone failed.' }
$project = (Resolve-Path -LiteralPath $Destination).Path

function Run-Editor([string]$log, [string]$extra = '') {
    $arguments = "-batchmode -quit -accept-apiupdate -projectPath `"$project`" -logFile `"$project/$log`" $extra"
    $run = Start-Process -FilePath $Editor -ArgumentList $arguments -WindowStyle Hidden -PassThru
    $run.WaitForExit()
    return $run.ExitCode
}

# A desktop-only copy can start without asking OpenXR to load a missing headset.
$settings = Join-Path $project 'Assets/XR/XRGeneralSettingsPerBuildTarget.asset'
$contents = [IO.File]::ReadAllText($settings)
$pat = '(?s)(m_Name: Standalone Settings.*?m_InitManagerOnStart: )1'
[IO.File]::WriteAllText($settings, [regex]::Replace($contents,$pat,'${1}0',1))
$scene = Join-Path $project 'Assets/Scenes/SampleScene.unity'
$contents = [IO.File]::ReadAllText($scene)
$pattern = '(m_EditorClassIdentifier: Assembly-CSharp::ModelGenerationServerTest_Voxel\r?\n  generateUrl: )[^\r\n]+'
if ([regex]::Matches($contents,$pattern).Count -ne 1) { throw 'Unexpected scene component layout.' }
[IO.File]::WriteAllText($scene,[regex]::Replace($contents,$pattern,{param($m) $m.Groups[1].Value+$Server.TrimEnd('/')+'/generate'}))

$exitCode = Run-Editor 'desktop-import.log'
if ($Editor -match '6000\.5\.2f1' -and $exitCode -ne 0) {
    # The 6000.5 API updater migrates GUID. These Meta 201/85 scripts still
    # require an integer key. Replace private package-cache files atomically.
    $packages = Get-ChildItem (Join-Path $project 'Library/PackageCache') -Directory -Filter 'com.meta.*'
    foreach ($pkg in $packages) {
        foreach ($file in Get-ChildItem $pkg.FullName -Recurse -Filter '*.cs' -File) {
            $old = [IO.File]::ReadAllText($file.FullName)
            $new = $old.Replace('GetInstanceID()', 'GetEntityId().GetHashCode()').Replace('UnityEditor.GUID','UnityEngine.GUID')
            if ($new -ne $old) {
                $temp = $file.FullName + '.desktop-tmp'
                [IO.File]::WriteAllText($temp,$new)
                [IO.File]::Move($temp,$file.FullName,$true)
            }
        }
    }
} elseif ($exitCode -ne 0) { throw "Import failed. See $project/desktop-import.log" }
$result = Run-Editor 'desktop-validation.log' '-executeMethod QuestVoxelEditorValidation.RunBatch'
if ($result -ne 0) { throw "Validation failed. See $project/desktop-validation.log" }
Write-Output "Desktop project verified: $project"
