# City Bus Route Tracking & Alert System

A cloud-native transportation web platform built for a **B.Tech Cloud Computing** project. Commuters can register, log in, explore city bus routes, view simulated bus locations on an interactive OpenStreetMap dashboard, record travel history, and receive automated email notifications through Amazon SNS.

---

## Technology Stack

- **Frontend:** HTML5, CSS3, JavaScript, Bootstrap 5, Bootstrap Icons, Leaflet.js, OpenStreetMap
- **Backend:** Python, Flask, Flask Sessions, Werkzeug Password Hashing, Boto3
- **AWS Cloud Services:**
  - **Amazon EC2:** Cloud virtual server hosting the Flask + Gunicorn application
  - **Amazon DynamoDB:** Serverless NoSQL database (`Users`, `BusRoutes`, `BusTracking`, `TravelHistory`)
  - **Amazon SNS:** Email notification service for registration, login, and bus updates
  - **AWS IAM:** Instance Role granting EC2 secure, secret-free access to DynamoDB and SNS
- **Tooling:** GitHub, Python Virtual Environment (`venv`)

---

## Project Structure

```text
CityBusCloudTracker/
├── app.py                      # Main Flask application (routes, auth, APIs, error handlers)
├── config.py                   # Configuration loader (.env, Local Demo Mode vs AWS Mode)
├── requirements.txt            # Python dependencies
├── .env.example                # Environment variable template
├── .gitignore                  # Git ignore rules
├── aws/
│   └── iam-policy.json         # Least-privilege IAM policy for EC2 role
├── scripts/
│   ├── setup_dynamodb.py       # Creates the 4 DynamoDB tables + GSIs and seeds sample data
│   └── setup_sns.py            # Creates Amazon SNS topics and subscribes emails
├── services/
│   ├── seed_data.py            # Sample bus routes, simulated bus coordinates & starter history
│   ├── storage.py              # Unified DynamoDB + Local JSON Demo storage layer
│   └── notifications.py        # Amazon SNS email notifications + Demo logger
├── static/
│   ├── css/style.css           # Blue/White/Light-Grey commercial UI theme
│   └── js/
│       ├── main.js             # Shared UI behaviors & demo login autofill
│       ├── tracking.js         # Leaflet.js map, simulated bus movement & SNS alerts
│       └── routes.js           # Client-side route search and service filter
├── templates/
│   ├── base_public.html        # Public layout (Navbar + Footer)
│   ├── base_dashboard.html     # Authenticated layout (Sidebar + Topbar)
│   ├── index.html              # Home Page
│   ├── register.html           # Registration Page
│   ├── login.html              # Login Page
│   ├── dashboard.html          # Commuter Dashboard
│   ├── tracking.html           # Bus Tracking Page (Leaflet + OpenStreetMap)
│   ├── routes.html             # Bus Routes Page (6 sample routes)
│   ├── history.html            # Travel History Page
│   ├── profile.html            # User Profile & SNS Subscription Page
│   └── errors/                 # 404 & 500 error pages
└── tests/
    └── test_app.py             # Automated unit & integration test suite
```

---

## Quick Start (Local Demo Mode — No AWS Account Required)

By default (`USE_AWS=false`), the website runs in **Local Demo Mode**, storing data in `data/demo_db.json` and logging simulated SNS emails to `data/notifications_log.json`.

### 1. Open Terminal in the Project Folder
```powershell
cd CityBusCloudTracker
```

### 2. Create & Activate Python Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux / Ubuntu EC2:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Run the Flask Website
```bash
python app.py
```

Open your browser and visit: **http://127.0.0.1:5000**

### Demo Account Credentials
On the Login page, click **Auto-Fill** or use:
- **Email:** `demo@citybus.local`
- **Password:** `Demo@1234`

> **Note on GPS Data:** The bus tracking page displays **simulated sample GPS coordinates** moving along Andhra Pradesh route waypoints (Nellore, Gudur, Kavali, Tirupati, Vijayawada, Guntur, Visakhapatnam, and Anakapalle) for educational demonstration. It is clearly labeled in the UI and API responses as demo data.

---

## AWS Cloud Deployment Guide (EC2 + DynamoDB + SNS + IAM)

Follow these steps when deploying to AWS:

### Step 1: Create IAM Role for EC2
1. Open **AWS Console → IAM → Policies → Create policy**.
2. Choose **JSON** and paste the contents of `aws/iam-policy.json`. Name it `CityBusTrackerEC2Policy`.
3. Go to **IAM → Roles → Create role**.
4. Select **AWS service → EC2**, attach `CityBusTrackerEC2Policy`, and name the role `EC2-CityBusTracker-Role`.

### Step 2: Launch Amazon EC2 Instance
1. Launch an **Ubuntu Server 24.04 LTS** (or Amazon Linux 2023) `t2.micro` / `t3.micro` instance.
2. Under **Advanced details → IAM instance profile**, attach `EC2-CityBusTracker-Role`.
3. In **Security Group** inbound rules, allow:
   - `SSH (22)` from your IP
   - `HTTP (80)` from `0.0.0.0/0`
   - `Custom TCP (5000)` from `0.0.0.0/0` (for direct Flask testing)

### Step 3: Clone Project & Setup Virtual Environment on EC2
```bash
sudo apt update && sudo apt install -y python3-pip python3-venv git
git clone <your-github-repo-url>
cd CityBusCloudTracker
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Step 4: Create DynamoDB Tables
Run the included setup script (uses your EC2 IAM Role automatically):
```bash
python scripts/setup_dynamodb.py
```
This creates and seeds:
- `Users` (Partition Key: `user_id`, GSI: `email-index`)
- `BusRoutes` (Partition Key: `route_id`)
- `BusTracking` (Partition Key: `bus_id`, GSI: `route_id-index`)
- `TravelHistory` (Partition Key: `journey_id`, GSI: `user_id-index`)

### Step 5: Create Amazon SNS Topics & Confirm Email
```bash
python scripts/setup_sns.py --email your-email@example.com
```
1. Copy the printed `SNS_USER_ALERTS_TOPIC_ARN` and `SNS_BUS_ALERTS_TOPIC_ARN` into your `.env` file.
2. Open your email inbox and click **Confirm subscription** in both AWS Notification emails. (AWS SNS will not deliver emails until a subscription is confirmed.)

### Step 6: Enable AWS Mode in `.env`
Edit `.env`:
```ini
FLASK_SECRET_KEY=replace-with-a-long-random-secret
FLASK_DEBUG=false
USE_AWS=true
AWS_REGION=ap-south-1
SNS_USER_ALERTS_TOPIC_ARN=arn:aws:sns:ap-south-1:123456789012:CityBusTracker-UserAlerts
SNS_BUS_ALERTS_TOPIC_ARN=arn:aws:sns:ap-south-1:123456789012:CityBusTracker-BusUpdates
```

### Step 7: Run with Gunicorn on EC2
```bash
gunicorn -w 2 -b 0.0.0.0:5000 app:app
```
Visit `http://<YOUR-EC2-PUBLIC-IP>:5000` in your browser.

---

## Pushing to GitHub

```bash
git init
git add .
git commit -m "Initial commit: City Bus Route Tracking & Alert System"
git branch -M main
git remote add origin https://github.com/<your-username>/CityBusCloudTracker.git
git push -u origin main
```

---

## Running Automated Tests

```bash
python -m unittest discover -s tests -v
```
