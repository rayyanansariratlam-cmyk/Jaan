import os
import re
import asyncio
import hashlib
from datetime import datetime, timedelta
from typing import Dict, Optional, List
from functools import wraps
from bson import ObjectId
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, Message, Contact
from pyrogram.enums import ChatMemberStatus
from pymongo import MongoClient
from dotenv import load_dotenv
import pytz

load_dotenv()

# ==================== CONFIGURATION ====================
BOT_TOKEN = os.getenv('8736388514:AAH4OQp5dWRAO4xiTs2nkAngdnNExYjwRss')
API_ID = int(os.getenv('34460831'))
API_HASH = os.getenv('0f8dc2cc44adc1f072dc4da15f3f3da8')
MONGO_URI = os.getenv('MONGO_URI')
ADMIN_IDS = [int(x) for x in os.getenv('8170952537', '').split(',')]
CHANNEL_USERNAME = os.getenv('@RolexServerOfficial', '')
QR_IMAGE_URL = os.getenv('https://kommodo.ai/i/qF4FLWL7wK3SjLsyNmH1', 'https://example.com/qr.png')
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', 'admin123')

# Initialize MongoDB
mongo_client = MongoClient(MONGO_URI)
db = mongo_client.telegram_key_bot

# Collections
users_col = db.users
payments_col = db.payments
apk_prices_col = db.apk_prices
referral_bonus_col = db.referral_bonus
user_requests_col = db.user_requests

# Initialize Flask app
flask_app = Flask(__name__)
flask_app.secret_key = os.getenv('FLASK_SECRET_KEY', 'your-secret-key-here')
login_manager = LoginManager()
login_manager.init_app(flask_app)

# Initialize Pyrogram bot
app = Client("key_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

# ==================== DATABASE FUNCTIONS ====================
def init_db():
    """Initialize database with default values"""
    # Default APK prices
    default_prices = [
        {"apk_name": "Rolex X Android", "duration": "5hr", "price": 50},
        {"apk_name": "Rolex X Android", "duration": "1 Day", "price": 100},
        {"apk_name": "Rolex X Android", "duration": "3 Day", "price": 150},
        {"apk_name": "Rolex X Android", "duration": "7 Day", "price": 300},
        {"apk_name": "Rolex X Android", "duration": "15 Day", "price": 500},
        {"apk_name": "Rolex X Android", "duration": "30 Day", "price": 700},
        {"apk_name": "Rolex X Android", "duration": "60 Day", "price": 1000},
        {"apk_name": "BanpansMod", "duration": "5hr", "price": 50},
        {"apk_name": "BanpansMod", "duration": "1 Day", "price": 100},
        {"apk_name": "BanpansMod", "duration": "3 Day", "price": 150},
        {"apk_name": "BanpansMod", "duration": "7 Day", "price": 300},
        {"apk_name": "BanpansMod", "duration": "15 Day", "price": 500},
        {"apk_name": "BanpansMod", "duration": "30 Day", "price": 700},
        {"apk_name": "BanpansMod", "duration": "60 Day", "price": 1000},
    ]
    
    for price in default_prices:
        if not apk_prices_col.find_one({"apk_name": price["apk_name"], "duration": price["duration"]}):
            apk_prices_col.insert_one(price)
    
    # Default referral bonus
    if not referral_bonus_col.find_one({"setting": "bonus_amount"}):
        referral_bonus_col.insert_one({"setting": "bonus_amount", "value": 50})

def get_user(user_id: int) -> Dict:
    """Get or create user"""
    user = users_col.find_one({"user_id": user_id})
    if not user:
        user = {
            "user_id": user_id,
            "username": None,
            "contact": None,
            "is_blocked": False,
            "ref_by": None,
            "created_at": datetime.now(pytz.UTC)
        }
        users_col.insert_one(user)
    return user

def update_user(user_id: int, data: Dict):
    """Update user data"""
    users_col.update_one({"user_id": user_id}, {"$set": data}, upsert=True)

def get_apk_price(apk_name: str, duration: str) -> Optional[int]:
    """Get price for specific APK and duration"""
    price_data = apk_prices_col.find_one({"apk_name": apk_name, "duration": duration})
    return price_data["price"] if price_data else None

def calculate_expiry(duration: str) -> datetime:
    """Calculate expiry timestamp from duration"""
    now = datetime.now(pytz.UTC)
    
    if "hr" in duration:
        hours = int(duration.replace("hr", ""))
        return now + timedelta(hours=hours)
    elif "Day" in duration:
        days = int(duration.split()[0])
        return now + timedelta(days=days)
    else:
        return now + timedelta(days=30)  # default

def generate_key() -> str:
    """Generate unique license key"""
    import random
    import string
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=16))

def check_rate_limit(user_id: int) -> bool:
    """Check if user exceeded rate limit (3 requests per hour)"""
    one_hour_ago = datetime.now(pytz.UTC) - timedelta(hours=1)
    count = payments_col.count_documents({
        "user_id": user_id,
        "created_at": {"$gte": one_hour_ago}
    })
    return count < 3

# ==================== BOT KEYBOARDS ====================
def get_main_keyboard():
    """Main menu keyboard"""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛒 BUY KEYS", callback_data="buy_keys")],
        [InlineKeyboardButton("🔑 MY KEYS", callback_data="my_keys")],
        [InlineKeyboardButton("🔗 REFERRAL", callback_data="referral")],
        [InlineKeyboardButton("📞 SUPPORT", callback_data="support")],
        [InlineKeyboardButton("👤 PROFILE", callback_data="profile")]
    ])

def get_apk_keyboard():
    """APK selection keyboard"""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📱 Rolex X Android", callback_data="apk:Rolex X Android")],
        [InlineKeyboardButton("🎮 BanpansMod", callback_data="apk:BanpansMod")],
        [InlineKeyboardButton("🔙 Back", callback_data="back_main")]
    ])

def get_duration_keyboard(apk_name: str):
    """Duration selection keyboard"""
    durations = ["5hr", "1 Day", "3 Day", "7 Day", "15 Day", "30 Day", "60 Day"]
    buttons = []
    
    for duration in durations:
        price = get_apk_price(apk_name, duration)
        if price:
            buttons.append([InlineKeyboardButton(f"⏱ {duration} - ₹{price}", callback_data=f"duration:{apk_name}:{duration}")])
    
    buttons.append([InlineKeyboardButton("🔙 Back", callback_data="back_apk")])
    return InlineKeyboardMarkup(buttons)

# ==================== BOT HANDLERS ====================
async def check_force_join(client: Client, user_id: int) -> bool:
    """Check if user has joined required channel"""
    if not CHANNEL_USERNAME:
        return True
    
    try:
        member = await client.get_chat_member(CHANNEL_USERNAME, user_id)
        return member.status in [ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER]
    except:
        return False

@app.on_message(filters.command("start"))
async def start_command(client: Client, message: Message):
    user_id = message.from_user.id
    
    # Handle referral
    if len(message.text.split()) > 1:
        ref_code = message.text.split()[1]
        if ref_code.startswith("ref"):
            referrer_id = int(ref_code[3:])
            if referrer_id != user_id:
                user = get_user(user_id)
                if not user.get("ref_by"):
                    update_user(user_id, {"ref_by": referrer_id})
    
    # Force join check
    if not await check_force_join(client, user_id):
        channel_link = f"https://t.me/{CHANNEL_USERNAME}" if CHANNEL_USERNAME else "#"
        await message.reply(
            f"⚠️ **Please join our channel first!**\n\n"
            f"Click below to join and then press /start again.\n"
            f"[Join Channel 🔗]({channel_link})",
            disable_web_page_preview=True
        )
        return
    
    # Save user
    user = get_user(user_id)
    update_user(user_id, {
        "username": message.from_user.username,
        "last_active": datetime.now(pytz.UTC)
    })
    
    # Welcome message
    welcome_text = (
        f"🎉 **Welcome to Key Store Bot!**\n\n"
        f"👋 Hello {message.from_user.first_name},\n\n"
        f"💎 **Your one-stop solution for premium keys!**\n\n"
        f"✅ **Features:**\n"
        f"• Instant key delivery\n"
        f"• 24/7 automated system\n"
        f"• Secure payments\n"
        f"• Referral earnings\n\n"
        f"📌 **Use the buttons below to get started!**"
    )
    
    await message.reply(welcome_text, reply_markup=get_main_keyboard())

@app.on_callback_query()
async def handle_callbacks(client: Client, callback_query: CallbackQuery):
    user_id = callback_query.from_user.id
    data = callback_query.data
    
    # Force join check for all actions
    if not await check_force_join(client, user_id):
        await callback_query.answer("Please join our channel first!", show_alert=True)
        return
    
    if data == "back_main":
        await callback_query.message.edit_text(
            "🏠 **Main Menu**\n\nChoose an option:",
            reply_markup=get_main_keyboard()
        )
    
    elif data == "buy_keys":
        await callback_query.message.edit_text(
            "📱 **Select APK:**\n\nChoose which APK you want to purchase:",
            reply_markup=get_apk_keyboard()
        )
    
    elif data.startswith("apk:"):
        apk_name = data.split(":", 1)[1]
        callback_query.user_data = {"apk": apk_name}
        await callback_query.message.edit_text(
            f"📦 **Selected:** {apk_name}\n\n"
            f"⏱ **Select duration:**",
            reply_markup=get_duration_keyboard(apk_name)
        )
    
    elif data.startswith("duration:"):
        _, apk_name, duration = data.split(":", 2)
        price = get_apk_price(apk_name, duration)
        
        callback_query.user_data = {
            "apk": apk_name,
            "duration": duration,
            "base_price": price
        }
        
        msg = await callback_query.message.edit_text(
            f"📦 **APK:** {apk_name}\n"
            f"⏱ **Duration:** {duration}\n"
            f"💰 **Price per device:** ₹{price}\n\n"
            f"🔢 **How many devices? (1-10)**\n\n"
            f"*Please type the number of devices*"
        )
        
        # Store state
        user_requests_col.update_one(
            {"user_id": user_id},
            {"$set": {"state": "awaiting_devices", "data": callback_query.user_data}},
            upsert=True
        )
    
    elif data == "my_keys":
        await show_my_keys(client, callback_query.message, user_id)
    
    elif data == "referral":
        await show_referral_info(client, callback_query.message, user_id)
    
    elif data == "profile":
        await show_profile(client, callback_query.message, user_id)
    
    elif data == "support":
        await callback_query.message.edit_text(
            "📞 **Support Center**\n\n"
            "For any issues or queries:\n"
            "• Contact: @support_username\n"
            "• Email: support@example.com\n\n"
            "Response time: 24-48 hours"
        )
    
    await callback_query.answer()

async def show_my_keys(client: Client, message: Message, user_id: int):
    """Show user's active keys"""
    now = datetime.now(pytz.UTC)
    keys = payments_col.find({
        "user_id": user_id,
        "status": "approved",
        "expiry": {"$gt": now}
    })
    
    if not keys:
        await message.edit_text(
            "🔑 **My Keys**\n\n"
            "❌ No active keys found!\n\n"
            "Use 🛒 BUY KEYS to purchase new keys.",
            reply_markup=get_main_keyboard()
        )
        return
    
    text = "🔑 **Your Active Keys**\n\n"
    for key in keys:
        expiry = key["expiry"]
        days_left = (expiry - now).days
        hours_left = (expiry - now).seconds // 3600
        
        text += f"━━━━━━━━━━━━━━━━━━\n"
        text += f"📱 **{key['apk']}**\n"
        text += f"🔐 Key: `{key['key']}`\n"
        text += f"💻 Devices: {key['devices']}\n"
        text += f"⏰ Expires: {days_left}d {hours_left}h\n\n"
    
    await message.edit_text(text, reply_markup=get_main_keyboard())

async def show_referral_info(client: Client, message: Message, user_id: int):
    """Show referral information"""
    user = get_user(user_id)
    bot_username = (await client.get_me()).username
    
    # Count referrals
    referral_count = users_col.count_documents({"ref_by": user_id})
    bonus_amount = referral_bonus_col.find_one({"setting": "bonus_amount"})["value"]
    total_earned = referral_count * bonus_amount
    
    text = (
        f"🔗 **Referral Program**\n\n"
        f"👥 **Your Referrals:** {referral_count}\n"
        f"💰 **Earned:** ₹{total_earned}\n"
        f"🎁 **Bonus per referral:** ₹{bonus_amount}\n\n"
        f"📎 **Your Referral Link:**\n"
        f"`https://t.me/{bot_username}?start=ref{user_id}`\n\n"
        f"💡 **How it works:**\n"
        f"1. Share your link with friends\n"
        f"2. They join using your link\n"
        f"3. When they make first purchase, you get ₹{bonus_amount} bonus!\n\n"
        f"🚀 **Start inviting now!**"
    )
    
    await message.edit_text(text, reply_markup=get_main_keyboard())

async def show_profile(client: Client, message: Message, user_id: int):
    """Show user profile"""
    user = get_user(user_id)
    
    # Count purchases
    total_purchases = payments_col.count_documents({"user_id": user_id, "status": "approved"})
    total_spent = payments_col.aggregate([
        {"$match": {"user_id": user_id, "status": "approved"}},
        {"$group": {"_id": None, "total": {"$sum": "$amount"}}}
    ])
    total_spent = list(total_spent)
    total_spent = total_spent[0]["total"] if total_spent else 0
    
    text = (
        f"👤 **Your Profile**\n\n"
        f"🆔 **User ID:** `{user_id}`\n"
        f"📝 **Username:** @{user.get('username', 'N/A')}\n"
        f"📅 **Joined:** {user['created_at'].strftime('%Y-%m-%d')}\n"
        f"🛍️ **Total Purchases:** {total_purchases}\n"
        f"💰 **Total Spent:** ₹{total_spent}\n\n"
        f"⭐ **Status:** {'Active' if not user.get('is_blocked') else 'Blocked'}"
    )
    
    await message.edit_text(text, reply_markup=get_main_keyboard())

@app.on_message(filters.text & ~filters.command("start"))
async def handle_text(client: Client, message: Message):
    """Handle text inputs (devices count, UTR, etc.)"""
    user_id = message.from_user.id
    text = message.text.strip()
    
    # Check for pending device input
    pending = user_requests_col.find_one({"user_id": user_id})
    
    if pending and pending.get("state") == "awaiting_devices":
        if text.isdigit() and 1 <= int(text) <= 10:
            devices = int(text)
            data = pending["data"]
            total = data["base_price"] * devices
            
            # Store in pending
            user_requests_col.update_one(
                {"user_id": user_id},
                {"$set": {
                    "state": "awaiting_confirmation",
                    "data": {**data, "devices": devices, "total": total}
                }}
            )
            
            confirm_text = (
                f"📋 **Order Summary**\n\n"
                f"📱 **APK:** {data['apk']}\n"
                f"⏱ **Duration:** {data['duration']}\n"
                f"💻 **Devices:** {devices}\n"
                f"💰 **Total Amount:** ₹{total}\n\n"
                f"✅ Confirm your order?"
            )
            
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ CONFIRM", callback_data="confirm_order")],
                [InlineKeyboardButton("❌ CANCEL", callback_data="cancel_order")]
            ])
            
            await message.reply(confirm_text, reply_markup=keyboard)
            await message.delete()
        else:
            await message.reply("❌ Please enter a valid number between 1 and 10.")
    
    elif pending and pending.get("state") == "awaiting_utr":
        if len(text) == 12 and text.isdigit():
            # Check duplicate UTR
            if payments_col.find_one({"utr": text}):
                await message.reply("❌ This UTR number already exists! Please check and send again.")
                return
            
            user_requests_col.update_one(
                {"user_id": user_id},
                {"$set": {"utr": text, "state": "awaiting_screenshot"}}
            )
            await message.reply("✅ UTR saved! Now please send the **payment screenshot** 📸")
        else:
            await message.reply("❌ Invalid UTR! Please send **12-digit** UTR number.")
    
    elif pending and pending.get("state") == "awaiting_screenshot":
        # This will be handled by photo handler
        pass

@app.on_message(filters.contact)
async def handle_contact(client: Client, message: Message):
    """Handle contact sharing"""
    user_id = message.from_user.id
    contact = message.contact
    
    # Save contact
    update_user(user_id, {"contact": contact.phone_number})
    
    pending = user_requests_col.find_one({"user_id": user_id})
    if pending and pending.get("state") == "awaiting_contact":
        data = pending["data"]
        
        # Show payment details
        payment_text = (
            f"💳 **Payment Details**\n\n"
            f"💰 **Amount:** ₹{data['total']}\n"
            f"🏦 **UPI ID:** `sell@okhdfcbank`\n"
            f"📱 **Scan QR:** [Click here]({QR_IMAGE_URL})\n\n"
            f"📝 **Instructions:**\n"
            f"1. Send exact amount to above UPI\n"
            f"2. Click 'I HAVE PAID' button below\n"
            f"3. Send 12-digit UTR number\n"
            f"4. Send payment screenshot\n\n"
            f"⚠️ **Important:** Send screenshot within 10 minutes!"
        )
        
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 I HAVE PAID", callback_data="paid")]
        ])
        
        await message.reply(payment_text, reply_markup=keyboard, disable_web_page_preview=True)
        user_requests_col.update_one({"user_id": user_id}, {"$set": {"state": "awaiting_payment_confirm"}})

@app.on_callback_query()
async def more_callbacks(client: Client, callback_query: CallbackQuery):
    user_id = callback_query.from_user.id
    data = callback_query.data
    
    if data == "confirm_order":
        pending = user_requests_col.find_one({"user_id": user_id})
        if pending and pending.get("state") == "awaiting_confirmation":
            # Request contact
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("📱 Share Contact", request_contact=True)]
            ])
            
            await callback_query.message.edit_text(
                "📞 **Verification Required**\n\n"
                "Please share your contact number to proceed with payment.",
                reply_markup=keyboard
            )
            
            user_requests_col.update_one({"user_id": user_id}, {"$set": {"state": "awaiting_contact"}})
    
    elif data == "cancel_order":
        user_requests_col.delete_one({"user_id": user_id})
        await callback_query.message.edit_text(
            "❌ Order cancelled.\n\n"
            "Use /start to begin again."
        )
    
    elif data == "paid":
        pending = user_requests_col.find_one({"user_id": user_id})
        if pending and pending.get("state") == "awaiting_payment_confirm":
            await callback_query.message.edit_text(
                "✅ **Great!**\n\n"
                "Now please send:\n"
                "1️⃣ **12-digit UTR number** (as text)\n"
                "2️⃣ **Payment screenshot** (as photo)\n\n"
                "⚠️ Make sure UTR is exactly 12 digits!"
            )
            user_requests_col.update_one({"user_id": user_id}, {"$set": {"state": "awaiting_utr"}})
    
    await callback_query.answer()

@app.on_message(filters.photo)
async def handle_screenshot(client: Client, message: Message):
    """Handle payment screenshot"""
    user_id = message.from_user.id
    pending = user_requests_col.find_one({"user_id": user_id})
    
    if pending and pending.get("state") == "awaiting_screenshot":
        # Rate limit check
        if not check_rate_limit(user_id):
            await message.reply("❌ Rate limit exceeded! You can only make 3 requests per hour. Please try again later.")
            return
        
        # Save screenshot file_id
        screenshot = message.photo[-1].file_id
        data = pending["data"]
        
        # Create payment record
        payment = {
            "user_id": user_id,
            "apk": data["apk"],
            "duration": data["duration"],
            "devices": data["devices"],
            "amount": data["total"],
            "utr": pending.get("utr"),
            "screenshot": screenshot,
            "status": "pending",
            "created_at": datetime.now(pytz.UTC)
        }
        
        result = payments_col.insert_one(payment)
        request_id = str(result.inserted_id)
        
        # Notify admins
        for admin_id in ADMIN_IDS:
            try:
                await client.send_message(
                    admin_id,
                    f"🆕 **New Payment Request**\n\n"
                    f"🆔 Request ID: `{request_id}`\n"
                    f"👤 User: {user_id}\n"
                    f"📱 APK: {data['apk']}\n"
                    f"💰 Amount: ₹{data['total']}\n"
                    f"🔢 UTR: {pending.get('utr')}\n\n"
                    f"[🔴 VIEW IN ADMIN PANEL](http://yourdomain.com/admin/request/{request_id})",
                    disable_web_page_preview=True
                )
            except:
                pass
        
        await message.reply(
            "✅ **Payment Request Submitted!**\n\n"
            f"🆔 Request ID: `{request_id}`\n\n"
            "Our team will verify your payment shortly.\n"
            "You'll receive your key within 5-10 minutes.\n\n"
            "Thank you for your patience! 🙏"
        )
        
        user_requests_col.delete_one({"user_id": user_id})

# ==================== FLASK ADMIN PANEL ====================
class Admin(UserMixin):
    def __init__(self, id):
        self.id = id

@login_manager.user_loader
def load_user(user_id):
    if int(user_id) in ADMIN_IDS:
        return Admin(user_id)
    return None

@flask_app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        password = request.form.get('password')
        if password == ADMIN_PASSWORD:
            session['admin_authenticated'] = True
            return redirect(url_for('dashboard'))
        return render_template('login.html', error='Invalid password')
    return render_template('login.html')

@flask_app.route('/admin/logout')
def admin_logout():
    session.pop('admin_authenticated', None)
    return redirect(url_for('admin_login'))

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('admin_authenticated'):
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated_function

@flask_app.route('/admin/dashboard')
@admin_required
def dashboard():
    total_users = users_col.count_documents({})
    pending_requests = payments_col.count_documents({"status": "pending"})
    approved_requests = payments_col.count_documents({"status": "approved"})
    
    earnings = payments_col.aggregate([
        {"$match": {"status": "approved"}},
        {"$group": {"_id": None, "total": {"$sum": "$amount"}}}
    ])
    total_earnings = list(earnings)
    total_earnings = total_earnings[0]["total"] if total_earnings else 0
    
    return render_template('dashboard.html', 
                         total_users=total_users,
                         pending_requests=pending_requests,
                         approved_requests=approved_requests,
                         total_earnings=total_earnings)

@flask_app.route('/admin/requests')
@admin_required
def requests_list():
    pending = list(payments_col.find({"status": "pending"}).sort("created_at", -1))
    return render_template('requests.html', requests=pending)

@flask_app.route('/admin/request/<request_id>', methods=['GET', 'POST'])
@admin_required
def view_request(request_id):
    payment = payments_col.find_one({"_id": ObjectId(request_id)})
    if not payment:
        return "Request not found", 404
    
    if request.method == 'POST':
        action = request.form.get('action')
        
        if action == 'approve':
            key = request.form.get('key')
            expiry = calculate_expiry(payment['duration'])
            
            payments_col.update_one(
                {"_id": ObjectId(request_id)},
                {"$set": {
                    "status": "approved",
                    "key": key,
                    "expiry": expiry,
                    "approved_by": "admin"
                }}
            )
            
            # Send key to user
            user_id = payment['user_id']
            text = (
                f"✅ **Payment Approved!**\n\n"
                f"🔑 **Your Key:** `{key}`\n"
                f"📱 **APK:** {payment['apk']}\n"
                f"⏱ **Duration:** {payment['duration']}\n"
                f"💻 **Devices:** {payment['devices']}\n"
                f"⏰ **Expires:** {expiry.strftime('%Y-%m-%d %H:%M UTC')}\n\n"
                f"💡 **How to use:**\n"
                f"1. Download the APK\n"
                f"2. Enter this key\n"
                f"3. Enjoy premium features!\n\n"
                f"Thank you for your purchase! 🎉"
            )
            
            # Send notification via bot
            asyncio.create_task(send_key_to_user(user_id, text))
            
            # Give referral bonus if applicable
            user = get_user(user_id)
            if user.get('ref_by'):
                bonus_amount = referral_bonus_col.find_one({"setting": "bonus_amount"})["value"]
                # Credit bonus to referrer (you can implement wallet system)
                
            return jsonify({"status": "success"})
        
        elif action == 'reject':
            reason = request.form.get('reason')
            payments_col.update_one(
                {"_id": ObjectId(request_id)},
                {"$set": {"status": "rejected"}}
            )
            
            # Send rejection message
            text = (
                f"❌ **Payment Rejected!**\n\n"
                f"**Reason:** {reason}\n\n"
                f"Please contact support for assistance.\n"
                f"Support: @support_username"
            )
            
            asyncio.create_task(send_key_to_user(payment['user_id'], text))
            return jsonify({"status": "success"})
    
    return render_template('request_detail.html', request=payment)

@flask_app.route('/admin/apks', methods=['GET', 'POST'])
@admin_required
def manage_apks():
    if request.method == 'POST':
        apk_name = request.form.get('apk_name')
        duration = request.form.get('duration')
        price = int(request.form.get('price'))
        
        apk_prices_col.update_one(
            {"apk_name": apk_name, "duration": duration},
            {"$set": {"price": price}},
            upsert=True
        )
        return jsonify({"status": "success"})
    
    apks = list(apk_prices_col.find())
    return render_template('apks.html', apks=apks)

@flask_app.route('/admin/users')
@admin_required
def manage_users():
    users = list(users_col.find().sort("created_at", -1).limit(100))
    return render_template('users.html', users=users)

@flask_app.route('/admin/user/<int:user_id>/block')
@admin_required
def block_user(user_id):
    update_user(user_id, {"is_blocked": True})
    return jsonify({"status": "success"})

@flask_app.route('/admin/user/<int:user_id>/unblock')
@admin_required
def unblock_user(user_id):
    update_user(user_id, {"is_blocked": False})
    return jsonify({"status": "success"})

@flask_app.route('/admin/broadcast', methods=['GET', 'POST'])
@admin_required
def broadcast():
    if request.method == 'POST':
        message = request.form.get('message')
        
        # Send to all users
        all_users = users_col.find({"is_blocked": False})
        
        async def send_broadcast():
            for user in all_users:
                try:
                    await app.send_message(user['user_id'], message)
                except:
                    pass
        
        asyncio.create_task(send_broadcast())
        return jsonify({"status": "success"})
    
    return render_template('broadcast.html')

@flask_app.route('/admin/referral', methods=['GET', 'POST'])
@admin_required
def manage_referral():
    if request.method == 'POST':
        bonus = int(request.form.get('bonus_amount'))
        referral_bonus_col.update_one(
            {"setting": "bonus_amount"},
            {"$set": {"value": bonus}},
            upsert=True
        )
        return jsonify({"status": "success"})
    
    bonus = referral_bonus_col.find_one({"setting": "bonus_amount"})
    return render_template('referral.html', bonus=bonus['value'] if bonus else 50)

async def send_key_to_user(user_id: int, text: str):
    """Send key to user via bot"""
    try:
        await app.send_message(user_id, text)
    except:
        pass

# ==================== HTML TEMPLATES ====================
# Create templates directory with these files

# templates/login.html
login_html = """
<!DOCTYPE html>
<html>
<head>
    <title>Admin Login</title>
    <style>
        body {
            font-family: Arial, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            margin: 0;
            padding: 0;
            display: flex;
            justify-content: center;
            align-items: center;
            height: 100vh;
        }
        .login-container {
            background: white;
            padding: 40px;
            border-radius: 10px;
            box-shadow: 0 0 20px rgba(0,0,0,0.1);
            width: 300px;
        }
        h2 {
            text-align: center;
            color: #333;
            margin-bottom: 30px;
        }
        input {
            width: 100%;
            padding: 10px;
            margin: 10px 0;
            border: 1px solid #ddd;
            border-radius: 5px;
        }
        button {
            width: 100%;
            padding: 10px;
            background: #667eea;
            color: white;
            border: none;
            border-radius: 5px;
            cursor: pointer;
        }
        button:hover {
            background: #5a67d8;
        }
        .error {
            color: red;
            text-align: center;
            margin-top: 10px;
        }
    </style>
</head>
<body>
    <div class="login-container">
        <h2>Admin Login</h2>
        <form method="POST">
            <input type="password" name="password" placeholder="Enter Password" required>
            <button type="submit">Login</button>
        </form>
        {% if error %}
        <div class="error">{{ error }}</div>
        {% endif %}
    </div>
</body>
</html>
"""

# templates/dashboard.html
dashboard_html = """
<!DOCTYPE html>
<html>
<head>
    <title>Dashboard</title>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        body {
            font-family: Arial, sans-serif;
            background: #f4f4f4;
        }
        .sidebar {
            width: 250px;
            background: #2c3e50;
            color: white;
            position: fixed;
            height: 100%;
            padding: 20px;
        }
        .sidebar h2 {
            margin-bottom: 30px;
        }
        .sidebar a {
            color: white;
            text-decoration: none;
            display: block;
            padding: 10px;
            margin: 5px 0;
            border-radius: 5px;
        }
        .sidebar a:hover {
            background: #34495e;
        }
        .content {
            margin-left: 250px;
            padding: 20px;
        }
        .stats {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
            gap: 20px;
            margin-bottom: 30px;
        }
        .stat-card {
            background: white;
            padding: 20px;
            border-radius: 10px;
            box-shadow: 0 2px 5px rgba(0,0,0,0.1);
        }
        .stat-card h3 {
            color: #666;
            margin-bottom: 10px;
        }
        .stat-card .number {
            font-size: 32px;
            font-weight: bold;
            color: #2c3e50;
        }
        h1 {
            margin-bottom: 20px;
        }
    </style>
</head>
<body>
    <div class="sidebar">
        <h2>Key Bot Admin</h2>
        <a href="/admin/dashboard">📊 Dashboard</a>
        <a href="/admin/requests">💰 Payment Requests</a>
        <a href="/admin/apks">📱 Manage APKs</a>
        <a href="/admin/users">👥 Users</a>
        <a href="/admin/broadcast">📢 Broadcast</a>
        <a href="/admin/referral">🔗 Referral Settings</a>
        <a href="/admin/logout">🚪 Logout</a>
    </div>
    <div class="content">
        <h1>Dashboard</h1>
        <div class="stats">
            <div class="stat-card">
                <h3>Total Users</h3>
                <div class="number">{{ total_users }}</div>
            </div>
            <div class="stat-card">
                <h3>Pending Requests</h3>
                <div class="number">{{ pending_requests }}</div>
            </div>
            <div class="stat-card">
                <h3>Approved Requests</h3>
                <div class="number">{{ approved_requests }}</div>
            </div>
            <div class="stat-card">
                <h3>Total Earnings</h3>
                <div class="number">₹{{ total_earnings }}</div>
            </div>
        </div>
    </div>
</body>
</html>
"""

# Create templates directory and write files
os.makedirs('templates', exist_ok=True)

with open('templates/login.html', 'w') as f:
    f.write(login_html)

with open('templates/dashboard.html', 'w') as f:
    f.write(dashboard_html)

# ==================== MAIN FUNCTION ====================
async def main():
    """Main function to run bot and web server"""
    init_db()
    
    # Start Flask in a separate thread
    import threading
    flask_thread = threading.Thread(target=lambda: flask_app.run(host='0.0.0.0', port=5000, debug=False, use_reloader=False))
    flask_thread.start()
    
    print("🤖 Bot is running...")
    print("🌐 Admin panel: http://localhost:5000/admin/login")
    
    await app.run()

if __name__ == "__main__":
    asyncio.run(main())