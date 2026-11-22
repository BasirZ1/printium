# Printium v1 — Minimal Tkinter UI with Polling Loop
import base64
import os

import win32print
import subprocess
import tkinter as tk
from tkinter.scrolledtext import ScrolledText
import threading
import time
import requests
from pathlib import Path
from reportlab.lib.pagesizes import A5, portrait
from reportlab.pdfgen import canvas

from helpers import is_token_expired
from storage import save_tokens, load_tokens, clear_tokens

# Configurations
SERVER_GET_URL = "https://zmt.basirsoft.tech/get-print-jobs"
MARK_PRINTED_URL = "https://zmt.basirsoft.tech/mark-printed"
DOWNLOAD_FOLDER = Path.cwd() / "print_jobs"
SUMATRA_PATH = str(Path.cwd() / "sumatra.exe")
POLL_INTERVAL = 5  # seconds

TENANT = "zmt"

# Ensure download folder exists
DOWNLOAD_FOLDER.mkdir(exist_ok=True)

LOGIN_URL = "https://zmt.basirsoft.tech/login"  # your CurtainsDB login endpoint
REFRESH_URL = "https://zmt.basirsoft.tech/refresh-token"  # your CurtainsDB login endpoint


def login_dialog(root):
    from tkinter import simpledialog, messagebox

    username = simpledialog.askstring("Login", "Username:", parent=root)
    password = simpledialog.askstring("Login", "Password:", show="*", parent=root)

    if username and password:
        try:
            resp = requests.post(LOGIN_URL, json={
                "username": username,
                "password": password,
                "tenant": TENANT
            })
            resp.raise_for_status()
            data = resp.json()
            access_token = data.get("accessToken")
            refresh_token = data.get("refreshToken")

            if not access_token or not refresh_token:
                raise ValueError("No tokens returned")

            save_tokens(access_token, refresh_token)
            messagebox.showinfo("Login", "Login successful")
            return True
        except Exception as e:
            messagebox.showerror("Login Failed", str(e))
            return False
    return False


def get_valid_token():
    access, refresh = load_tokens()
    if not access:
        return None

    if is_token_expired(access) and refresh:
        # Only call server if token is expired
        try:
            resp = requests.post(REFRESH_URL, json={"refreshToken": refresh})
            resp.raise_for_status()
            data = resp.json()
            save_tokens(data["accessToken"], data["refreshToken"])
            return data["accessToken"]
        except Exception:
            clear_tokens()
            return None

    return access


def get_default_printer():
    return win32print.GetDefaultPrinter()


def save_file_from_base64(filename, base64_data):
    file_path = DOWNLOAD_FOLDER / filename
    img_temp_path = file_path.with_suffix('.png')

    # Decode Base64 to PNG
    with open(img_temp_path, 'wb') as img_file:
        img_file.write(base64.b64decode(base64_data))

    return img_temp_path


def create_pdf_from_image(image_path):
    pdf_path = image_path.with_suffix('.pdf')

    c = canvas.Canvas(str(pdf_path), pagesize=portrait(A5))
    width, height = A5
    c.drawImage(str(image_path), 0, 0, width, height)
    c.save()
    image_path.unlink(missing_ok=True)

    return pdf_path


def silent_print_pdf(self, pdf_path, copies=1):
    try:
        args = [
            SUMATRA_PATH,
            '-print-to-default',
            '-silent',
            '-print-settings', f"{copies}x",
            str(pdf_path)
        ]
        subprocess.run(args, check=True)
        return True
    except Exception as e:
        self.log(f"Print failed for {pdf_path.name}. Exception: {e}")
        return False


class PrintiumApp:
    def __init__(self, _root):
        self.root = _root
        self.root.title("Printium — Auto Printer")

        self.status_label = tk.Label(_root, text="Status: Idle", font=("Arial", 12))
        self.status_label.pack(pady=5)

        self.log_text = ScrolledText(_root, width=60, height=20, state='disabled')
        self.log_text.pack(padx=10, pady=5)

        self.start_button = tk.Button(_root, text="Start Printing", command=self.start_polling)
        self.start_button.pack(pady=5)

        self.stop_button = tk.Button(_root, text="Stop Printing", command=self.stop_polling, state='disabled')
        self.stop_button.pack(pady=5)

        self.polling = False
        self.last_job_id = None
        self.log(f"Default printer: {get_default_printer()}")

    def log(self, message):
        self.log_text['state'] = 'normal'
        self.log_text.insert(tk.END, f"{message}\n")
        self.log_text.yview(tk.END)
        self.log_text['state'] = 'disabled'

    def start_polling(self):
        if not os.getenv("PRINTIUM_JWT"):
            success = login_dialog(self.root)
            if not success:
                return  # abort polling if login failed
        self.polling = True
        self.status_label.config(text="Status: Running")
        self.start_button.config(state='disabled')
        self.stop_button.config(state='normal')
        threading.Thread(target=self.poll_loop, daemon=True).start()

    def stop_polling(self):
        self.polling = False
        self.status_label.config(text="Status: Stopped")
        self.start_button.config(state='normal')
        self.stop_button.config(state='disabled')

    def logout(self):
        clear_tokens()
        self.polling = False
        self.status_label.config(text="Status: Stopped")
        self.start_button.config(state='normal')

    def mark_as_printed(self, job_id):
        jwt_token = os.getenv("PRINTIUM_JWT")
        headers = {"Authorization": f"Bearer {jwt_token}"}
        try:
            requests.post(MARK_PRINTED_URL, json={"job_id": job_id}, headers=headers)
        except Exception as e:
            self.log(f"Failed to mark job {job_id} as printed: {e}")

    def poll_loop(self):
        while self.polling:
            try:
                token = get_valid_token()
                if not token:
                    self.log("JWT expired or invalid, stopping polling.")
                    self.polling = False
                    return

                headers = {"Authorization": f"Bearer {token}"}
                params = {"since": self.last_job_id or 0}
                response = requests.get(SERVER_GET_URL, params=params, headers=headers)
                if response.status_code == 200:
                    jobs = response.json().get("jobs", [])
                    for job in jobs:
                        job_id = job['id']
                        file_name = job['file_name']
                        file_content_base64 = job['file_content_base64']
                        copies = job.get('copies', 1)  # Default to 1 copy if not specified

                        # Process job
                        self.log(f"Received job {job_id} — {copies} copies")

                        image_path = save_file_from_base64(file_name, file_content_base64)
                        pdf_path = create_pdf_from_image(image_path)

                        # Silent Print
                        result = silent_print_pdf(self, pdf_path, copies=copies)

                        if result:
                            self.mark_as_printed(job_id)
                            self.log(f"Job {job_id} printed successfully.")
                            self.last_job_id = job_id
                        else:
                            self.log(f"Failed to print job {job_id}.")

                else:
                    self.log(f"Server returned response: {response}")

            except Exception as e:
                self.log(f"Error in polling loop: {e}")

            time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    root = tk.Tk()
    app = PrintiumApp(root)
    root.mainloop()
