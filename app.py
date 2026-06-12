import os
import time
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_socketio import SocketIO
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from dotenv import load_dotenv
import pytchat

load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv("SECRET_KEY", "default-secret-key")
DB_PATH = "database.db"

# --- Inisialisasi Database SQLite ---
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS pengaturan (
            kunci TEXT PRIMARY KEY,
            nilai TEXT
        )
    ''')
    # Isi default jika belum ada data agar tidak error di awal
    cursor.execute("INSERT OR IGNORE INTO pengaturan (kunci, nilai) VALUES ('id_live_biasa', 'ID_DEFAULT_BIASA')")
    cursor.execute("INSERT OR IGNORE INTO pengaturan (kunci, nilai) VALUES ('id_live_shorts', 'ID_DEFAULT_SHORTS')")
    conn.commit()
    conn.close()

init_db()

def ambil_pengaturan(kunci):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT nilai FROM pengaturan WHERE kunci = ?", (kunci,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else ""

def simpan_pengaturan(kunci, nilai):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO pengaturan (kunci, nilai) VALUES (?, ?)", (kunci, nilai))
    conn.commit()
    conn.close()

# --- Setup Flask-Login & Socket.IO ---
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
socketio = SocketIO(app, async_mode='gevent', handle_signals=False, cors_allowed_origins="*")

class User(UserMixin):
    def __init__(self, id):
        self.id = id

@login_manager.user_loader
def load_user(user_id):
    if user_id == os.getenv("ADMIN_USERNAME", "admin"):
        return User(user_id)
    return None

waktu_terakhir_chat = time.time()
sinyal_restart_stream = False  # Flag pemicu reconnect dari interface web

def tarik_chat_youtube():
    """Background task membaca chat dengan fitur deteksi real-time perubahan ID via SQLite"""
    global waktu_terakhir_chat, sinyal_restart_stream
    
    while True:
        id_biasa = ambil_pengaturan('id_live_biasa')
        id_shorts = ambil_pengaturan('id_live_shorts')

        # Lewati proses jika ID masih bawaan default atau kosong
        if not id_biasa or not id_shorts or "ID_DEFAULT" in id_biasa:
            print("[SISTEM] Menunggu ID Live diisi melalui web interface...")
            socketio.sleep(5)
            continue

        print(f"[SISTEM] Menghubungkan ke Live Chat (Biasa: {id_biasa}, Shorts: {id_shorts})...")
        try:
            chat_biasa = pytchat.create(video_id=id_biasa)
            chat_shorts = pytchat.create(video_id=id_shorts)
            print("[SISTEM] BERHASIL TERHUBUNG KE YOUTUBE LIVE CHAT")
            
            waktu_terakhir_chat = time.time()
            sinyal_restart_stream = False

            while chat_biasa.is_alive() or chat_shorts.is_alive():
                # 1. Cek interupsi jika user mengganti ID di interface web
                if sinyal_restart_stream:
                    print("[SISTEM] Terdeteksi perubahan ID dari interface. Memutuskan koneksi lama...")
                    break

                # 2. Proteksi Freeze jika chat sepi terlalu lama (> 180 detik)
                if time.time() - waktu_terakhir_chat > 180:
                    print("[SISTEM] Chat freeze atau sepi terlalu lama. Melakukan koneksi ulang...")
                    break

                if chat_biasa.is_alive():
                    for c in chat_biasa.get().items:
                        kirim_ke_web(c, "REGULER")
                        waktu_terakhir_chat = time.time()

                if chat_shorts.is_alive():
                    for c in chat_shorts.get().items:
                        kirim_ke_web(c, "SHORTS")
                        waktu_terakhir_chat = time.time()

                socketio.sleep(0.5)

        except Exception as e:
            print(f"[SISTEM] Terjadi Error saat mengambil chat: {e}")
        
        print("[SISTEM] Menutup koneksi, mencoba menyambung kembali dalam 5 detik...")
        socketio.sleep(5)

def kirim_ke_web(c, tipe_stream):
    payload = {
        "stream_type": tipe_stream,
        "author": c.author.name,
        "avatar": c.author.imageUrl,
        "message": c.message,
        "is_owner": c.author.isChatOwner,
        "is_mod": c.author.isChatModerator,
        "is_member": c.author.isChatSponsor
    }
    socketio.emit('new_chat', payload)

# --- Routes HTTP ---

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if username == os.getenv("ADMIN_USERNAME", "admin") and password == os.getenv("ADMIN_PASSWORD", "admin123"):
            user = User(username)
            login_user(user)
            return redirect(url_for('index'))
        else:
            flash('Username atau password salah, Pak.')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/')
@login_required
def index():
    id_biasa = ambil_pengaturan('id_live_biasa')
    id_shorts = ambil_pengaturan('id_live_shorts')
    # Jika masih bernilai default di DB, kosongkan form agar rapi
    if "ID_DEFAULT" in id_biasa: id_biasa = ""
    if "ID_DEFAULT" in id_shorts: id_shorts = ""
    return render_template('index.html', id_biasa=id_biasa, id_shorts=id_shorts)

@app.route('/update_id', methods=['POST'])
@login_required
def update_id():
    global sinyal_restart_stream
    id_biasa = request.form.get('id_live_biasa', '').strip()
    id_shorts = request.form.get('id_live_shorts', '').strip()
    
    if id_biasa and id_shorts:
        simpan_pengaturan('id_live_biasa', id_biasa)
        simpan_pengaturan('id_live_shorts', id_shorts)
        sinyal_restart_stream = True  # Trigger background thread untuk reconnect
        flash('ID Live Stream berhasil diperbarui, sistem otomatis menyambung ulang, Pak!')
    else:
        flash('Gagal memperbarui, pastikan kedua ID terisi.')
        
    return redirect(url_for('index'))

if __name__ == "__main__":
    socketio.start_background_task(tarik_chat_youtube)
    socketio.run(app, host='0.0.0.0', port=5000, debug=False)