from pathlib import Path

p = Path("app.py")
txt = p.read_text(encoding="utf-8")

line1 = "from routes.datalab_craft_routes import datalab_craft_bp"
line2 = "app.register_blueprint(datalab_craft_bp)"

if line1 not in txt:
    anchor = "if __name__"
    if anchor in txt:
        txt = txt.replace(anchor, f"{line1}\n{line2}\n\n{anchor}", 1)
    else:
        txt = txt + f"\n{line1}\n{line2}\n"
    p.write_text(txt, encoding="utf-8")
    print("[OK] Registered datalab_craft_bp in app.py")
else:
    print("[SKIP] Already registered")
