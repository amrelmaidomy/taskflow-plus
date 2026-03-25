TaskFlow Plus - Advanced Flask To-Do / Study Planner

Features included:
- Register / Login / Logout
- Roles: User and Admin
- Add, edit, delete, complete tasks
- Subtasks
- Tags
- Search and filtering
- Reminders (shown in dashboard if due within 24h)
- Calendar view
- Dark mode / Light mode
- Import / Export CSV & JSON
- File attachments
- Activity log
- Gamification: points + badges
- Admin dashboard

Default admin account:
Email: admin@example.com
Password: admin123

How to run:
1) Open terminal in this folder
2) Install packages:
   pip install -r requirements.txt
3) Run app:
   python app.py
4) Open browser:
   http://127.0.0.1:5000

Notes:
- Change SECRET_KEY in app.py before real deployment.
- This project uses SQLite database file: tasks.db
- Uploaded files are stored in the uploads folder.

Features from your list that are only partially implemented:
- Notifications: implemented as in-app reminders, not email sending.
- Drag & Drop: not implemented in this version.
- Google/GitHub login: not implemented in this version.
- Offline mode: not implemented in this version.
- Team projects: not implemented in this version.
- AI suggestions: not implemented in this version.
