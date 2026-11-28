# Starts the kit's server.py on port 8030 for the demo. Keys stay in .env; nothing here prints them.
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PORT = "8030"
$env:OPENAI_BASE_URL = "http://127.0.0.1:8787/v1"
$env:MEMORY_IMPL = "demo.demo_system:DemoMemory"
$env:MEMENTO_MODEL_DIR = "C:\Users\divya\hackathons\memento\models"
$env:HF_HUB_OFFLINE = "1"
$env:PYTHONUTF8 = "1"
$env:OBS_DIR = "runs/demo/obs"
py -3.12 server.py
