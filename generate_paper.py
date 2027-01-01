import os
import json
import smtplib
import datetime
from zoneinfo import ZoneInfo
from email.message import EmailMessage

import requests
import feedparser
import icalendar
import recurring_ical_events
from jinja2 import Template
from weasyprint import HTML
from google import genai
from google.genai import types

# Day 1 of your push-up progression (edit this anytime you want to reset)
PUSHUP_START_DATE = datetime.date(2027, 1, 1)

DEFAULT_FEEDS = [
    "https://feeds.npr.org/1001/rss.xml",
    "https://feeds.arstechnica.com/arstechnica/index",
    "https://westseattleblog.com/feed/",
    "https://www.seattletimes.com/seattle-news/feed/",
]

DAILY_TOPICS = {
    "Monday": "a turning point in U.S. or military history",
    "Tuesday": "an engineering, infrastructure, or science breakthrough (how something everyday actually works)",
    "Wednesday": "Pacific Northwest or Seattle local history",
    "Thursday": "economics, decision theory, or a classic mental model",
    "Friday": "world history or geopolitics",
    "Saturday": "space, architecture, or an overlooked historical biography",
    "Sunday": "a surprising historical coincidence or origin story of a common phrase/invention",
}

today_name = datetime.datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%A")
today_topic = DAILY_TOPICS[today_name]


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


def get_workday_schedule(today_date):
    ics_url = os.environ.get("OUTLOOK_ICS_URL", "").strip()
    if not ics_url:
        return []
    try:
        resp = requests.get(ics_url, timeout=15)
        resp.raise_for_status()
        cal = icalendar.Calendar.from_ical(resp.content)
        local_tz = ZoneInfo("America/Los_Angeles")
        start_dt = datetime.datetime.combine(today_date, datetime.time.min, tzinfo=local_tz)
        end_dt = datetime.datetime.combine(today_date, datetime.time.max, tzinfo=local_tz)
        events = recurring_ical_events.of(cal).between(start_dt, end_dt)

        agenda = []
        for ev in events:
            dtstart = ev.get("DTSTART").dt
            if isinstance(dtstart, datetime.datetime):
                t_local = dtstart.astimezone(local_tz)
                time_label = t_local.strftime("%-I:%M %p")
                sort_key = t_local.timestamp()
            else:
                time_label = "All Day"
                sort_key = 0
            title = str(ev.get("SUMMARY", "Busy"))
            agenda.append({"time": time_label, "title": title, "sort": sort_key})

        agenda.sort(key=lambda x: x["sort"])
        return agenda
    except Exception as e:
        print(f"Calendar fetch skipped: {e}")
        return []


def get_pushup_pyramid(today_date):
    """Gradual daily pyramid progression from 4-5 max reps up to 100 total reps."""
    day_num = max(1, (today_date - PUSHUP_START_DATE).days + 1)

    # Target total reps climbs smoothly: starts at 16 on Day 1, hits 100 around Day 85
    target_total = min(100, 15 + day_num)

    # Determine peak set size (starts at 4 reps, scales gradually up to 10)
    peak = min(10, 4 + ((day_num - 1) // 12))

    # Build classic pyramid rungs: 1, 2, ... peak ... 2, 1
    rungs = list(range(1, peak + 1)) + list(range(peak - 1, 0, -1))
    current_sum = sum(rungs)

    # If target_total is higher than one pyramid, repeat clean sub-max sets
    extra_reps = max(0, target_total - current_sum)
    if extra_reps > 0:
        # Spread extra reps in comfortable sets of 3 to 5 reps (no failure)
        set_size = 4 if day_num < 30 else 5
        while extra_reps >= set_size:
            rungs.append(set_size)
            extra_reps -= set_size
        if extra_reps > 0:
            rungs.append(extra_reps)

    return {
        "day_num": day_num,
        "target_total": sum(rungs),
        "peak": peak,
        "rungs": rungs,
        "summary": " – ".join(str(r) for r in rungs),
    }


def get_headlines(max_items=10):
    feeds = DEFAULT_FEEDS
    headlines = []
    for url in feeds:
        try:
            parsed = feedparser.parse(url)
            for entry in parsed.entries[:4]:
                headlines.append(f"- {entry.title}")
        except Exception:
            continue
    return "\n".join(headlines[:max_items]) or "- No headlines fetched today."


def generate_content(date_str, weather, headlines, day_num):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    prompt = f"""
You are the editor of a crisp, zero-fluff daily newspaper delivered to a Kindle Scribe every morning.
Today is {date_str} (Program Day {day_num}) in Seattle, WA ({weather}).

Here are today's raw news headlines:
{headlines}

Return ONLY valid JSON with this exact schema:
{{
  "daily_focus": "One sharp, motivating 1-2 sentence framing for the day, followed by a quote from one of the Stoics.",
  "news_briefs": [
    {{"headline": "Short headline", "summary": "2 concise sentences summarizing why it matters."}}
  ],
 "ai_module": {{
    "topic": "Short practical AI topic (e.g., RAG, agent workflows, evaluation, prompt architecture, local models)",
    "lesson": "2 concise, concrete paragraphs explaining the concept like you're briefing a smart IT Project Manager over coffee—no heavy math, no academic jargon. Define any technical term in 5 words or fewer, use a real-world analogy, and include how it could apply to King County Metro.",
    "takeaway": "One sharp sentence.",
    "question": "One short application question to answer by hand."
  }},
  "pm_module": {{
    "topic": "Short IT Project Management topic (e.g., cutover planning, stakeholder alignment, risk registers, vendor management, hybrid Agile/Waterfall)",
    "lesson": "2 concise, concrete paragraphs geared toward an experienced IT PM running hardware/software modernization projects.",
    "takeaway": "One sharp sentence.",
    "question": "One short application question to answer by hand."
  }},
  "history_module": {{
    "topic": "Short, punchy headline about {today_topic}",
    "lesson": "150-200 words written in a crisp, engaging magazine style—like a short coffee-table essay—on {today_topic}.",
    "takeaway": "One bolded 'Remember This:' takeaway sentence."
  }}
}}

Include 4 news_briefs. Keep text tight and high-signal so it prints cleanly across 5 pages.
"""

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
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
    today_date = now.date()
    date_str = now.strftime("%A, %B %d, %Y")
    weather = get_seattle_weather()
    headlines = get_headlines()
    agenda = get_workday_schedule(today_date)
    pushup_plan = get_pushup_pyramid(today_date)

    content = generate_content(date_str, weather, headlines, pushup_plan["day_num"])

    with open("template.html", "r", encoding="utf-8") as f:
        template = Template(f.read())

    html_out = template.render(
        date_str=date_str,
        weather_summary=weather,
        agenda=agenda,
        pushup_plan=pushup_plan,
        content=content,
    )

    pdf_path = "morning_dispatch.pdf"
    HTML(string=html_out).write_pdf(pdf_path)
    send_to_kindle(pdf_path, date_str)
    print(f"Sent {pdf_path} to Kindle successfully.")


if __name__ == "__main__":
    main()
