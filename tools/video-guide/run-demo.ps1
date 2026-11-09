# Video guide demo server on throwaway synthetic data. ASCII only. Never opens real data; no mail is sent.
# Each run builds a new database in %TEMP%, so a recording never depends on an earlier one.
param([int]$Port = 8350, [string]$Python = '')
$app = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Python) { $Python = Join-Path (Split-Path $app -Parent) 'qc-platforma-pilot-preqc\.venv\Scripts\python.exe' }
$data = Join-Path $env:TEMP ('qcp-video-demo-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force $data | Out-Null
$env:QCP_AGENT = '1'; $env:QCP_DEMO_LOGIN = '1'; $env:QCP_BASE_URL = ''; $env:QCP_SMTP_HOST = ''
$env:QCP_DATA_DIR = $data
$env:QCP_DATABASE_URL = 'sqlite:///' + ($data.Replace([char]92, '/')) + '/platform.db'
$env:QCP_DISTRIBUTOR_DB = Join-Path $data 'distributor.sqlite'
$env:QCP_QC_WORKBOOK = Join-Path $data 'no-workbook.xlsx'
$env:QCP_PREQC_FIELD_VISIBLE = '1'; $env:QCP_PREQC_REQUIRE_SURVEYOR = '1'   # demo only: the pilot mode that shows Pre-QC to a surveyor
# Only makes the real Google button look enabled on the login page; the recording never follows it.
$env:QCP_GOOGLE_CLIENT_ID = 'video-demo-not-a-client'; $env:QCP_GOOGLE_CLIENT_SECRET = 'video-demo-not-a-secret'
$env:PYTHONWARNINGS = 'ignore'; $env:PYTHONIOENCODING = 'utf-8'
Set-Location $app
$meta = Join-Path $PSScriptRoot '.demo-meta.json'
& $Python -B (Join-Path $PSScriptRoot 'demo_seed.py') $app $data $meta
if ($LASTEXITCODE -ne 0) { Write-Output 'Seed failed'; exit 1 }
Write-Output "READY port $Port version $(git rev-parse --short HEAD)"
& $Python -B -m uvicorn app.main:app --host 127.0.0.1 --port $Port --log-level warning
