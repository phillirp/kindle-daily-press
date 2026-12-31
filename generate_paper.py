import os
import json
import smtplib
import datetime
from zoneinfo import ZoneInfo
from email.message import EmailMessage

import requests
import feedparser
from jinja2 import Template
from weasyprint import HTML
from google import genai
from google.genai import types

DEFAULT_FEEDS = [
    "https://feeds.npr.org/1001/rss.xml",
    "https://feeds.arstechnica.com/arstechnica/index",
    "https://www.seattletimes.com/seattle-news/feed/",
]


def get_seattle_weather():
    try:
        url = (
            "https://api.open-meteo.com/v1/forecast"
            "?latitude=47.56&longitude=-122.36"
            "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
            "&temperature_unit=fahrenheit&timezone=America/Los_Angeles&forecast_days=1"
        )
        data = requests.get(url, timeout=10).json()["daily"]
        high = round(data["temperature_2m_max"][0])
        low = round(data["temperature_2m_min"][0])
        rain = data["precipitation_probability_max"][0]
        return f"High {high}° / Low {low}°F • {rain}% rain"
    except Exception:
        return "Weather unavailable"


def get_headlines(max_items=10):
    env_feeds = os.environ.get("RSS_FEEDS", "").strip()
    feeds = [f.strip() for f in env_feeds.split(",") if f.strip()] if env_feeds else DEFAULT_FEEDS
    headlines = []
    for url in feeds:
        try:
            parsed = feedparser.parse(url)
            for entry in parsed.entries[:4]:
                headlines.append(f"- {entry.title}")
        except Exception:
            continue
    return "\n".join(headlines[:max_items]) or "- No headlines fetched today."


def generate_content(date_str, weather, headlines):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    # Auto-pick an available Flash model on this API key
    available = [
        m.name.replace("models/", "")
        for m in client.models.list()
        if "generateContent" in (m.supported_actions or [])
        and "gemini" in m.name.lower()
    ]
    print("Available Gemini models:", available)

    # Prefer a Flash model, otherwise use the first available Gemini model
    model_name = next((m for m in available if "flash" in m), available[0])
    print("Using model:", model_name)

    prompt = f"""
You are the editor of a crisp, zero-fluff daily newspaper delivered to a Kindle Scribe every morning.
Today is {date_str} in Seattle, WA ({weather}).

Here are today's raw news headlines:
{headlines}

Return ONLY valid JSON with this exact schema:
{{
  "daily_focus": "One sharp, motivating 1-2 sentence framing for the day.",
  "news_briefs": [
    {{"headline": "Short headline", "summary": "2-3 concise sentences summarizing why it matters."}}
  ],
  "learning": {{
    "topic": "Short topic name (rotate through systems thinking, leadership, history, mental models, science, or practical engineering)",
    "subtitle": "Intriguing one-line subtitle",
    "paragraphs": ["Paragraph 1 (concise)", "Paragraph 2 (concrete example)", "Paragraph 3 (practical application)"],
    "key_takeaway": "One memorable sentence.",
    "questions": ["Reflection question 1", "Reflection question 2"]
  }},
  "workout": {{
    "title": "Short title for a 20-30 min morning bodyweight/mobility/kettlebell-friendly routine",
    "notes": "One-sentence warm-up or pacing cue.",
    "exercises": [
      {{"name": "Exercise name", "prescription": "e.g., 3 × 12"}}
    ]
  }},
  "journal_prompt": "One thoughtful, grounded journal prompt for the morning."
}}

Include 4 news_briefs and 5-6 exercises. Keep text tight and high-signal so it prints cleanly on 4 pages.
"""

    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.7,
        ),
    )
    return json.loads(response.text)


def send_to_kindle(pdf_path, date_str):
    sender = os.environ["GMAIL_USER"]
    password = os.environ["GMAIL_APP_PASSWORD"]
    recipient = os.environ["KINDLE_EMAIL"]

    msg = EmailMessage()
    msg["Subject"] = f"Morning Dispatch - {date_str}"
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(f"Daily Kindle Scribe edition for {date_str}.")

    with open(pdf_path, "rb") as f:
        msg.add_attachment(
            f.read(),
            maintype="application",
            subtype="pdf",
            filename=f"Morning_Dispatch_{date_str.replace(' ', '_')}.pdf",
        )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(sender, password)
        smtp.send_message(msg)


def main():
    now = datetime.datetime.now(ZoneInfo("America/Los_Angeles"))
    date_str = now.strftime("%A, %B %d, %Y")
    weather = get_seattle_weather()
    headlines = get_headlines()

    content = generate_content(date_str, weather, headlines)

    with open("template.html", "r", encoding="utf-8") as f:
        template = Template(f.read())

    html_out = template.render(
        date_str=date_str,
        weather_summary=weather,
        content=content,
    )

    pdf_path = "morning_dispatch.pdf"
    HTML(string=html_out).write_pdf(pdf_path)
    send_to_kindle(pdf_path, date_str)
    print(f"Sent {pdf_path} to Kindle successfully.")


if __name__ == "__main__":
    main()
