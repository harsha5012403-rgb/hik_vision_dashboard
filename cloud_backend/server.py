#!/usr/bin/env python3
"""
Cloud Student Database API running on Google Cloud VM (hik-vm).
Stores students in SQLite and exposes a RESTful API for the dashboard.
"""

import os
import sqlite3
from datetime import datetime
from flask import Flask, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app)  # Enable CORS for dashboard access

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "students.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT UNIQUE NOT NULL,
                first_name TEXT NOT NULL,
                last_name TEXT,
                gender TEXT,
                phone TEXT,
                email TEXT,
                begin_time TEXT,
                end_time TEXT,
                photo_base64 TEXT,
                has_access INTEGER DEFAULT 1,
                hik_sync_status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()


@app.route("/", methods=["GET"])
@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "healthy",
        "service": "hik-vm-student-database",
        "cloud_project": "hik-produ",
        "vm_ip": "35.244.58.7",
        "timestamp": datetime.now().isoformat(),
    })


@app.route("/api/students", methods=["GET"])
def list_students():
    with get_db() as conn:
        cursor = conn.execute("SELECT * FROM students ORDER BY id DESC")
        rows = [dict(r) for r in cursor.fetchall()]
        return jsonify({"status": "success", "count": len(rows), "students": rows})


@app.route("/api/students", methods=["POST"])
def save_student():
    data = request.get_json(silent=True) or {}
    student_id = data.get("student_id") or data.get("personCode")
    first_name = data.get("first_name") or data.get("personGivenName")
    last_name = data.get("last_name") or data.get("personFamilyName", "")
    gender = str(data.get("gender", "1"))
    phone = data.get("phone") or data.get("phoneNo", "")
    email = data.get("email", "")
    begin_time = data.get("begin_time") or data.get("beginTime", "")
    end_time = data.get("end_time") or data.get("endTime", "")
    photo = data.get("photo_base64") or data.get("photo", "")
    has_access = 1 if data.get("has_access", data.get("grantAccess", True)) else 0
    hik_sync_status = data.get("hik_sync_status", "pending")

    if not student_id or not first_name:
        return jsonify({"status": "error", "message": "student_id and first_name are required"}), 400

    with get_db() as conn:
        conn.execute("""
            INSERT INTO students (
                student_id, first_name, last_name, gender, phone, email,
                begin_time, end_time, photo_base64, has_access, hik_sync_status, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(student_id) DO UPDATE SET
                first_name=excluded.first_name,
                last_name=excluded.last_name,
                gender=excluded.gender,
                phone=excluded.phone,
                email=excluded.email,
                begin_time=excluded.begin_time,
                end_time=excluded.end_time,
                photo_base64=excluded.photo_base64,
                has_access=excluded.has_access,
                hik_sync_status=excluded.hik_sync_status,
                updated_at=CURRENT_TIMESTAMP
        """, (
            student_id, first_name, last_name, gender, phone, email,
            begin_time, end_time, photo, has_access, hik_sync_status
        ))
        conn.commit()

    return jsonify({
        "status": "success",
        "message": f"Student {student_id} saved to cloud database on hik-vm.",
        "student": {
            "student_id": student_id,
            "first_name": first_name,
            "last_name": last_name,
            "gender": gender,
            "has_access": has_access,
            "hik_sync_status": hik_sync_status,
        }
    }), 201


@app.route("/api/students/<student_id>", methods=["DELETE"])
def delete_student(student_id):
    with get_db() as conn:
        cursor = conn.execute("DELETE FROM students WHERE student_id = ?", (student_id,))
        conn.commit()
        if cursor.rowcount > 0:
            return jsonify({"status": "success", "message": f"Student {student_id} deleted from cloud database."})
        return jsonify({"status": "not_found", "message": "Student not found"}), 404


# Initialize database schema at import time
init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=80)
