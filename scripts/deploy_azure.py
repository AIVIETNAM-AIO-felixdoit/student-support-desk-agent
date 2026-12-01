"""Deploy to Azure App Service. Usage: python scripts/deploy_azure.py
Builds the zip with forward-slash paths (Windows Compress-Archive breaks Linux imports)."""
import os, shutil, subprocess, tempfile, zipfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
z = os.path.join(tempfile.gettempdir(), "deskguard_deploy.zip")
with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
    for p in ["app.py", "requirements.txt"]:
        f.write(os.path.join(ROOT, p), p)
    for fn in os.listdir(os.path.join(ROOT, "agent")):
        if fn.endswith(".py"):
            f.write(os.path.join(ROOT, "agent", fn), "agent/" + fn)
az = shutil.which("az") or r"C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd"
subprocess.run([az, "webapp", "deploy", "-g", os.environ.get("AZ_RG", "deskguard-rg"),
                "-n", os.environ.get("AZ_APP", "deskguard-agent"), "--src-path", z, "--type", "zip"], check=True)
