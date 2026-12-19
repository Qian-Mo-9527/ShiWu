"""使用标准 Windows Python 和项目自带的 wheel 包离线打包。"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile

BASE = Path(__file__).resolve().parent
OFFLINE = BASE / "offline"
PROGRAMS = {"frontend": ("二手交易", "app.ico"), "backend": ("本地数据管理", "backend.ico")}


def check_python():
    if (sys.implementation.name != "cpython" or sysconfig.get_platform() != "win-amd64"
            or sys.version_info[:2] not in ((3, 12), (3, 13), (3, 14))
            or sysconfig.get_config_var("Py_GIL_DISABLED")):
        raise SystemExit("请使用 Windows x64 标准版 Python 3.12、3.13 或 3.14。")
    try:
        import ensurepip
        import sqlite3
        import tkinter
        import venv
    except (ImportError, RuntimeError) as exc:
        raise SystemExit(f"请通过 Python 安装程序补装 pip、Tcl/Tk 和标准库。\n{exc}") from exc
    try:
        tkinter.Tcl()
    except tkinter.TclError as exc:
        raise SystemExit(f"请通过 Python 安装程序修复 Tcl/Tk 组件。\n{exc}") from exc


def check_files(modules):
    files = ["offline/requirements.lock", "ui.py", "images.py", "store.py"]
    for module in modules:
        name, icon = PROGRAMS[module]
        files.extend([module + ".py", "assets/" + icon])
        if module == "backend":
            files.extend(["analytics.py", "clustering.py", "user_excel.py"])
        else:
            files.extend(["assets/lamp.png", "assets/camera.png"])
        target = BASE / (name + ".exe")
        if target.exists():
            # Windows 下运行中的 EXE 不能替换。先检查，避免打包结束时才发现。
            try:
                with target.open("r+b"):
                    pass
            except PermissionError as exc:
                raise SystemExit(f"请先关闭 {target.name} 并确认目录可写，再重新打包。") from exc
    missing = [file for file in files if not (BASE / file).is_file()]
    if missing:
        raise SystemExit("项目缺少文件，请完整复制拾物文件夹。\n" + "\n".join(missing))


def build(modules):
    check_files(modules)
    print(f"拾物离线打包    Python {sys.version.split()[0]}    Windows x64", flush=True)
    # 每次使用独立的临时环境，不复制也不复用其他电脑上的虚拟环境。
    with (tempfile.TemporaryDirectory(prefix="shiwu-") as work,
          tempfile.TemporaryDirectory(prefix=".shiwu-dist-", dir=BASE) as output):
        work = Path(work)
        env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX"):
            env.pop(key, None)
        env.update(PIP_CONFIG_FILE=os.devnull, PYINSTALLER_CONFIG_DIR=str(work / "cache"),
                   MPLCONFIGDIR=str(work / "mpl"))

        def run(python, step, *args):
            try:
                subprocess.run([python, "-I", "-B", "-X", "utf8", "-m", step, *args],
                               cwd=BASE, env=env, check=True)
            except subprocess.CalledProcessError as exc:
                hint = "请确认 offline 文件夹完整。" if step == "pip" else "请查看上方错误信息。"
                raise SystemExit(f"{step} 执行失败。{hint}") from exc

        print("正在创建临时环境并校验离线依赖…", flush=True)
        run(sys.executable, "venv", work / "env")
        python = work / "env" / "Scripts" / "python.exe"
        run(python, "pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir",
            "install", "--quiet", "--no-index", "--only-binary=:all:", "--require-hashes",
            "--find-links", OFFLINE, "-r", OFFLINE / "requirements.lock")
        run(python, "pip", "--isolated", "--disable-pip-version-check", "check")

        for module in modules:
            name, icon = PROGRAMS[module]
            print(f"正在打包 {name}.exe …", flush=True)
            args = ["PyInstaller", "--onefile", "--windowed", "--noupx", "--noconfirm",
                    "--log-level", "ERROR", "--name", name, "--icon", BASE / "assets" / icon,
                    "--specpath", work, "--workpath", work, "--distpath", output]
            if module == "backend":
                args += ["--hidden-import", "matplotlib.backends.backend_tkagg",
                         "--hidden-import", "sklearn.utils._cython_blas"]
            run(python, *args, BASE / (module + ".py"))

        # 所有目标成功生成后再替换同名 EXE，不写入 data 或 assets。
        for module in modules:
            filename = PROGRAMS[module][0] + ".exe"
            (Path(output) / filename).replace(BASE / filename)
            print(f"已生成 {BASE / filename}", flush=True)
    print("打包完成。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="打包拾物的 Windows 程序")
    parser.add_argument("module", nargs="?", choices=PROGRAMS)
    parser.add_argument("--check-python", action="store_true", help="只检查 Python 是否兼容")
    args = parser.parse_args()
    check_python()
    if args.check_python:
        sys.exit(0)
    try:
        build([args.module] if args.module else list(PROGRAMS))
    except OSError as exc:
        raise SystemExit(f"打包失败，请关闭正在使用的程序并检查目录权限及磁盘空间。\n{exc}") from exc

