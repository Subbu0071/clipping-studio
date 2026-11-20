import sys
import subprocess
import shutil

def check_python_version():
    print(f"Python version: {sys.version}")

def check_command_version(command):
    if shutil.which(command) is None:
        print(f"{command} not found in PATH.")
        return

    try:
        # Most CLI tools support --version or -version
        # ffmpeg/ffprobe use -version
        result = subprocess.run(
            [command, "-version"],
            capture_output=True,
            text=True,
            check=False
        )
        if result.returncode == 0:
            # Usually the first line contains the version info
            version_line = result.stdout.splitlines()[0]
            print(f"{command} version: {version_line}")
        else:
            print(f"Error checking {command} version (return code {result.returncode}).")
    except Exception as e:
        print(f"Could not check {command} version: {e}")

def main():
    print("--- Environment Verification ---")
    check_python_version()
    print("-" * 32)
    check_command_version("ffmpeg")
    check_command_version("ffprobe")
    print("--------------------------------")

if __name__ == "__main__":
    main()
