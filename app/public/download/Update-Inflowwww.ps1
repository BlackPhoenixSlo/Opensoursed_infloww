& {
$App = 'Inflowwww'
$Setup = 'Inflowwww-Setup-0.2.6.exe'
$Base = ''
$Version = '0.2.6'
$Drive = '10kATQC2UomgNH71ZtPXNhyp-fq--6UYN'
$Sha = ''
  $ErrorActionPreference = 'Stop'
  $ProgressPreference = 'SilentlyContinue'
  $tmp = $null

  function Find-App {
    $running = Get-Process -Name $App -ErrorAction SilentlyContinue | Where-Object { $_.Path } | Select-Object -First 1
    if ($running) { return $running.Path }
    foreach ($hive in 'HKCU:', 'HKLM:') {
      foreach ($key in Get-ChildItem "$hive\Software\Microsoft\Windows\CurrentVersion\Uninstall" -ErrorAction SilentlyContinue) {
        $entry = Get-ItemProperty $key.PSPath -ErrorAction SilentlyContinue
        if ($entry.DisplayName -notlike "$App *" -or -not $entry.DisplayIcon) { continue }
        $exe = ($entry.DisplayIcon -replace ',\d+$', '').Trim('"')
        if ($exe -like '*.exe' -and (Test-Path -LiteralPath $exe)) { return $exe }
      }
    }
    $guess = Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs') -Filter "$App.exe" -Recurse -Depth 1 -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($guess) { return $guess.FullName }
    return $null
  }

  function Get-File($url, $out) {
    try { Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $out; return $true } catch { return $false }
  }

  try {
    if ($env:OS -ne 'Windows_NT') { throw 'this script is for Windows only.' }
    if (-not $Setup -or -not $Version) { throw "this site has no $App installer to update from. Download it from the download page." }
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $file = Join-Path $tmp $Setup

    Write-Host "Downloading $Setup..."
    $ok = $Base -and (Get-File "$Base/$([Uri]::EscapeDataString($Setup))" $file)
    if (-not $ok -and $Drive) {
      Write-Host 'Trying the Google Drive copy...'
      $ok = Get-File "https://drive.usercontent.google.com/download?id=$Drive&export=download&confirm=t" $file
    }
    if (-not $ok) { throw 'the download failed. Check your internet connection and run the line again.' }
    $stream = [IO.File]::OpenRead($file)
    try { $magic = -join [char[]]@($stream.ReadByte(), $stream.ReadByte()) } finally { $stream.Close() }
    if ($magic -ne 'MZ') { throw "the download is not an installer. Run the line again, or download it from the download page." }
    if ($Sha -and (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash -ne $Sha.ToUpper()) {
      throw "$Setup failed its SHA-256 check. Run the line again."
    }

    $procs = @(Get-Process -Name $App -ErrorAction SilentlyContinue)
    if ($procs.Count) {
      Write-Host "Closing $App..."
      $procs | ForEach-Object { [void]$_.CloseMainWindow() }
      $procs | Wait-Process -Timeout 5 -ErrorAction SilentlyContinue
      Get-Process -Name $App -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
      $procs | Wait-Process -Timeout 15 -ErrorAction SilentlyContinue
    }

    Write-Host "Installing $App $Version..."
    $run = Start-Process -FilePath $file -ArgumentList '/S' -Wait -PassThru
    if ($run.ExitCode -ne 0) { throw "the installer stopped with code $($run.ExitCode). Run the line again." }

    $exe = Find-App
    if (-not $exe) { throw "$App $Version is installed, but $App.exe was not found. Open $App from the Start menu." }
    Write-Host "Opening $App..."
    Start-Process -FilePath $exe
  } catch {
    Write-Host "Stopped: $($_.Exception.Message)" -ForegroundColor Red
  } finally {
    if ($tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
  }
}
