import os
from datetime import datetime
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
import gspread

# --- CONFIGURATION ---
SERVICE_ACCOUNT_FILE = 'service_account.json'

DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive']
SHEETS_SCOPES = ['https://www.googleapis.com/auth/spreadsheets']

FOLDER_ID = '1Xi4G2o-_WAD29BzDyS6qsb2H7k-22tEx'  # Shared Drive folder ID
SPREADSHEET_ID = '1qqVpdeXxnSKaM4uAisUvKvev51mACID31QiYrKs_pDI'  # Google Sheet ID

PLATES_DIR = r'C:\Users\Chandan Kushwaha\Desktop\anpr\plates_detected'

# --- AUTHENTICATION ---
creds = Credentials.from_service_account_file(
    SERVICE_ACCOUNT_FILE,
    scopes=DRIVE_SCOPES + SHEETS_SCOPES
)

drive_service = build('drive', 'v3', credentials=creds)
sheet_client = gspread.authorize(creds)
sheet = sheet_client.open_by_key(SPREADSHEET_ID)
worksheet = sheet.sheet1  # Assumes using the first worksheet

# --- FUNCTION TO UPLOAD IMAGE TO DRIVE ---
def upload_image_to_drive(file_path):
    try:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"❌ File not found: {file_path}")
        if not file_path.lower().endswith(('.jpg', '.jpeg')):
            raise ValueError(f"❌ Not a JPEG image: {file_path}")

        file_metadata = {
            'name': os.path.basename(file_path),
            'parents': [FOLDER_ID]
        }

        media = MediaFileUpload(file_path, mimetype='image/jpeg')
        uploaded = drive_service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id'
        ).execute()

        file_id = uploaded['id']

        # Make public
        drive_service.permissions().create(
            fileId=file_id,
            body={'type': 'anyone', 'role': 'reader'}
        ).execute()

        # Return IMAGE() formula
        return f'https://drive.google.com/uc?id={file_id}'

    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"❌ Upload failed for {file_path}: {e}")
        return ""

# --- FUNCTION TO UPDATE GOOGLE SHEET ---
def update_sheet_with_plate(plate_number, image_url, location="Gate A", status="Detected"):
    now = datetime.now()
    entry_time = now.strftime('%Y-%m-%d %H:%M:%S')

    formula = f'=IMAGE("{image_url}")'

    row = [
        "",               # ID (auto or blank)
        plate_number,     # Plate
        entry_time,       # Entry
        "",               # Exit (blank initially)
        status,           # Status
        "",               # Duration
        location,         # Location
        formula           # Image
    ]

    worksheet.append_row(row, value_input_option='USER_ENTERED')
    print(f"✅ Updated sheet for {plate_number}")

# --- MAIN FUNCTION ---
def process_all_plates():
    for filename in os.listdir(PLATES_DIR):
        if filename.lower().endswith(('.jpg', '.jpeg')):
            file_path = os.path.join(PLATES_DIR, filename)
            plate_number = os.path.splitext(filename)[0]

            print(f"⏫ Uploading {filename}...")
            image_url = upload_image_to_drive(file_path)

            if image_url:
                update_sheet_with_plate(plate_number, image_url)
            else:
                print(f"❌ Skipped {filename} due to upload error.")

# --- RUN ---
if __name__ == '__main__':
    process_all_plates()
