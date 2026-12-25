from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytz
import requests
import streamlit as st
import streamlit.components.v1 as components
from geopy.distance import geodesic
from streamlit_autorefresh import st_autorefresh

BASE_DIR = Path(__file__).resolve().parent
PACIFIC = ZoneInfo("America/Los_Angeles")
API_HISTORY_DIR = BASE_DIR / "data" / "api_history"
API_HISTORY_RETENTION_DAYS = 30

from functions.ct_functions import (
    get_schedule,
    assign_train_type,
    is_northbound,
    get_service_alerts,
)

st.set_page_config(page_title="Home Dashboard", page_icon="🏡", layout="wide", initial_sidebar_state="collapsed")

# ---------- Styling ----------
st.markdown("""
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
  html, body, [class*="css"] { font-family: Inter, sans-serif; }
  .stApp { background: #0b1220; color: #e8eef8; }
  [data-testid="stHeader"] { background: rgba(11,18,32,0); }
  .block-container { padding-top: 1rem; padding-bottom: .5rem; max-width: 1800px; }
  .dash-header { display:flex; justify-content:space-between; align-items:center; gap:1rem; padding:18px 22px; margin-bottom:14px; border:1px solid #25344b; border-radius:16px; background:linear-gradient(120deg,#182941,#111d30); }
  .dash-title { font-size:26px; font-weight:700; color:#f4f7fc; }
  .dash-subtitle { color:#aebbd0; font-size:13px; margin-top:3px; }
  .clock { font-size:27px; font-weight:700; text-align:right; color:#fff; }
  .clock-date { color:#aebbd0; font-size:12px; text-align:right; }
  .panel-title { font-size:20px; font-weight:700; margin:2px 0 10px 0; color:#f4f7fc; }
  .panel-subtitle { font-size:11px; font-weight:600; letter-spacing:.09em; color:#91a4c0; margin-bottom:10px; }
  .panel { background:#111d30; border:1px solid #263750; border-radius:15px; padding:17px; min-height:540px; }
  .event { display:grid; grid-template-columns:100px 5px 1fr; gap:11px; padding:12px 0; border-bottom:1px solid #24334a; }
  .event:last-child { border-bottom:none; }
  .event-time { font-size:15px; color:#9fb0c8; padding-top:2px; font-weight:500; }
  .event-bar { border-radius:5px; background:#60a5fa; }
  .event-name { font-size:14px; font-weight:600; color:#eef4ff; overflow-wrap:anywhere; }
  .event-meta { font-size:11px; color:#9fb0c8; margin-top:4px; }
  .event.next-event { padding:18px 0; background:rgba(96,165,250,0.08); border-radius:8px; margin-bottom:8px; border:1px solid rgba(96,165,250,0.3); }
  .event.next-event .event-time { font-size:18px; font-weight:600; color:#fff; }
  .event.next-event .event-name { font-size:23px; font-weight:700; }
  .event.next-event .event-meta { font-size:15px; }
  .alert-card { display:flex; gap:9px; padding:8px 0; border-bottom:1px solid #24334a; }
  .alert-card:last-child { border-bottom:none; }
  .alert-icon { font-size:16px; line-height:1.2; padding-top:1px; }
  .alert-title { font-size:13px; font-weight:700; color:#eef4ff; overflow-wrap:anywhere; }
  .alert-desc { font-size:11px; color:#9fb0c8; margin-top:4px; line-height:1.45; overflow-wrap:anywhere; }
  .alert-time { font-size:10px; color:#7d8ea8; margin-top:4px; }
  .empty { padding:18px; border:1px dashed #33445d; border-radius:10px; color:#9fb0c8; font-size:13px; }
  iframe { border:0; border-radius:10px; }
  [data-testid="stAlert"] { border-radius:10px; }
</style>
""", unsafe_allow_html=True)

REFRESH_STOPWATCH_HTML = """
<!-- refresh-run: __REFRESH_RUN_ID__ -->
<style>body{margin:0}</style>
<div id="refresh-stopwatch" style="height:40px;display:flex;align-items:center;justify-content:flex-end;font-family:Inter,sans-serif;font-size:20px;color:#aebbd0;">Last refresh: 0s</div>
<script>
  const refreshStopwatch = document.getElementById("refresh-stopwatch");
  const refreshStartedAt = Date.now();
  function updateRefreshStopwatch() {
    const elapsedSeconds = Math.floor((Date.now() - refreshStartedAt) / 1000);
    refreshStopwatch.textContent = `Last refresh: ${elapsedSeconds}s`;
    refreshStopwatch.style.color = elapsedSeconds >= 70 ? "#ef4444" : "#aebbd0";
  }
  updateRefreshStopwatch();
  setInterval(updateRefreshStopwatch, 1000);
</script>
"""


def render_status_with_stopwatch(status_func, message):
    status_col, refresh_col = st.columns([4, 1])
    with status_col:
        status_func(message)
    with refresh_col:
        components.html(
            REFRESH_STOPWATCH_HTML.replace("__REFRESH_RUN_ID__", now.isoformat()),
            height=40,
        )


def get_calendar_list():
    """Fetch list of available calendars using Google Calendar OAuth credentials."""
    # Return early if a credential refresh is already in progress
    if st.session_state.credential_refresh_in_progress:
        return []

    credentials_path = BASE_DIR / "credentials.json"
    token_path = BASE_DIR / "token.json"
    if not credentials_path.exists():
        return []

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        scopes = ["https://www.googleapis.com/auth/calendar.readonly"]
        creds = Credentials.from_authorized_user_file(str(token_path), scopes) if token_path.exists() else None
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        if not creds or not creds.valid:
            st.session_state.credential_refresh_in_progress = True
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), scopes)
            creds = flow.run_local_server(port=0, open_browser=True)
            token_path.write_text(creds.to_json(), encoding="utf-8")
            st.session_state.credential_refresh_in_progress = False

        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        result = service.calendarList().list().execute()
        return result.get("items", [])
    except Exception:
        st.session_state.credential_refresh_in_progress = False
        return []


def get_calendar_events(calendar_ids=None):
    """Fetch today's events using Google Calendar OAuth credentials, if configured."""
    # Return early if a credential refresh is already in progress
    if st.session_state.credential_refresh_in_progress:
        return None, "Credential refresh in progress. Please complete authentication in the popup."

    credentials_path = BASE_DIR / "credentials.json"
    token_path = BASE_DIR / "token.json"
    if not credentials_path.exists():
        return None, "Google Calendar is not configured yet. Follow SETUP.md to enable the Calendar API and add credentials.json."

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        scopes = ["https://www.googleapis.com/auth/calendar.readonly"]
        creds = Credentials.from_authorized_user_file(str(token_path), scopes) if token_path.exists() else None
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        if not creds or not creds.valid:
            st.session_state.credential_refresh_in_progress = True
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), scopes)
            creds = flow.run_local_server(port=0, open_browser=True)
            token_path.write_text(creds.to_json(), encoding="utf-8")
            st.session_state.credential_refresh_in_progress = False

        now = dt.datetime.now(PACIFIC)
        start = now
        end = now + dt.timedelta(days=7)
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)

        all_events = []

        # Use provided calendar IDs or default to primary
        calendars_to_fetch = calendar_ids if calendar_ids else ["primary"]

        for calendar_id in calendars_to_fetch:
            result = service.events().list(
                calendarId=calendar_id, timeMin=start.isoformat(), timeMax=end.isoformat(),
                maxResults=50, singleEvents=True, orderBy="startTime"
            ).execute()
            all_events.extend(result.get("items", []))

        return all_events, None
    except Exception as exc:
        st.session_state.credential_refresh_in_progress = False
        return None, f"Could not load Google Calendar: {exc}"


def force_reauth_calendar():
    """Force re-authentication with Google Calendar by deleting the token file."""
    credentials_path = BASE_DIR / "credentials.json"
    token_path = BASE_DIR / "token.json"
    if not credentials_path.exists():
        return False, "Google Calendar is not configured yet. Follow SETUP.md to enable the Calendar API and add credentials.json."

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        # Delete existing token to force re-auth
        if token_path.exists():
            token_path.unlink()

        scopes = ["https://www.googleapis.com/auth/calendar.readonly"]
        st.session_state.credential_refresh_in_progress = True
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), scopes)
        creds = flow.run_local_server(port=0, open_browser=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
        st.session_state.credential_refresh_in_progress = False

        return True, "Successfully re-authenticated with Google Calendar!"
    except Exception as exc:
        st.session_state.credential_refresh_in_progress = False
        return False, f"Re-authentication failed: {exc}"


def event_time(event):
    start = event.get("start", {})
    end = event.get("end", {})
    if "dateTime" not in start:
        return "All day", "All day"
    start_dt = dt.datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone(PACIFIC)
    end_value = end.get("dateTime")
    end_dt = dt.datetime.fromisoformat(end_value.replace("Z", "+00:00")).astimezone(PACIFIC) if end_value else start_dt
    return start_dt.strftime("%-I:%M %p"), end_dt.strftime("%-I:%M %p")


def all_day_event_dates(event):
    start = event.get("start", {})
    end = event.get("end", {})
    start_date = dt.date.fromisoformat(start["date"])
    end_value = end.get("date")
    end_date = dt.date.fromisoformat(end_value) if end_value else start_date + dt.timedelta(days=1)
    if end_date <= start_date:
        end_date = start_date + dt.timedelta(days=1)
    return start_date, end_date


def calendar_event_key(event):
    start = event.get("start", {})
    end = event.get("end", {})
    summary = str(event.get("summary", "Untitled event")).strip().casefold()

    if "dateTime" in start:
        start_dt = dt.datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone(PACIFIC)
        end_value = end.get("dateTime")
        end_dt = dt.datetime.fromisoformat(end_value.replace("Z", "+00:00")).astimezone(PACIFIC) if end_value else start_dt
        return "timed", summary, start_dt, end_dt

    try:
        return "all-day", summary, *all_day_event_dates(event)
    except (KeyError, TypeError, ValueError):
        return "all-day", summary, start.get("date", ""), end.get("date", "")


def _record_api_history(endpoint: str, record: dict) -> None:
    try:
        API_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        request_at = dt.datetime.fromisoformat(record["request_at"])
        history_file = API_HISTORY_DIR / f"{request_at.date().isoformat()}.jsonl"
        with history_file.open("a", encoding="utf-8") as history:
            history.write(json.dumps(record, separators=(",", ":")) + "\n")

        retention_cutoff = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(
            days=API_HISTORY_RETENTION_DAYS
        )
        for old_file in API_HISTORY_DIR.glob("*.jsonl"):
            try:
                file_date = dt.date.fromisoformat(old_file.stem)
            except ValueError:
                continue
            if file_date < retention_cutoff:
                old_file.unlink()
    except (OSError, KeyError, TypeError, ValueError):
        pass


def _vehicle_monitoring_result(data: dict) -> dict:
    delivery = data.get("Siri", {}).get("ServiceDelivery", {})
    monitoring_delivery = delivery.get("VehicleMonitoringDelivery") or {}
    activities = monitoring_delivery.get("VehicleActivity") or []
    response_timestamp = delivery.get("ResponseTimestamp")
    observations = []

    for activity in activities:
        journey = activity.get("MonitoredVehicleJourney") or {}
        vehicle_ref = journey.get("VehicleRef")
        direction_ref = journey.get("DirectionRef") or ""
        direction = f"{direction_ref}B" if direction_ref else ""
        current_stop = journey.get("MonitoredCall") or {}
        vehicle_location = journey.get("VehicleLocation") or {}
        onward_calls = (journey.get("OnwardCalls") or {}).get("OnwardCall") or []
        stops = [current_stop, *[stop for stop in onward_calls if isinstance(stop, dict)]]

        for stop in stops:
            if not isinstance(stop, dict):
                continue
            observations.append(
                {
                    "train_number": vehicle_ref,
                    "direction": direction,
                    "line_type": journey.get("PublishedLineName"),
                    "origin": journey.get("OriginName"),
                    "destination": journey.get("DestinationName"),
                    "arrival_location": stop.get("StopPointName"),
                    "arrival_location_id": stop.get("StopPointRef"),
                    "api_arrival_time": stop.get("ExpectedArrivalTime"),
                    "scheduled_arrival_time": stop.get("AimedArrivalTime"),
                    "aimed_departure_time": stop.get("AimedDepartureTime"),
                    "train_latitude": vehicle_location.get("Latitude"),
                    "train_longitude": vehicle_location.get("Longitude"),
                }
            )

    return {
        "response_timestamp": response_timestamp,
        "observation_count": len(observations),
        "observations": observations,
    }


def _vehicle_monitoring_request() -> tuple[requests.Response, dict | None]:
    endpoint = "vehicle_monitoring"
    url = f"https://api.511.org/transit/VehicleMonitoring?api_key={st.secrets['511_key']}&agency=CT"
    started_at = dt.datetime.now(dt.timezone.utc)
    started = time.perf_counter()
    status_code = None
    error = None
    response_at = started_at
    result = None

    try:
        response = requests.get(url, timeout=20)
        status_code = response.status_code
        response_at = dt.datetime.now(dt.timezone.utc)
        if status_code == 200:
            try:
                result = _vehicle_monitoring_result(json.loads(response.content.decode("utf-8-sig")))
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
        elif error is None:
            error = response.text[:1000]
        return response, result
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        response_at = dt.datetime.now(dt.timezone.utc)
        raise
    finally:
        _record_api_history(
            endpoint,
            {
                "request_at": started_at.isoformat(),
                "response_at": response_at.isoformat(),
                "endpoint": endpoint,
                "url": "https://api.511.org/transit/VehicleMonitoring",
                "method": "GET",
                "status_code": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                "status": "success"
                if status_code == 200
                else "http_error"
                if status_code is not None
                else "request_error",
                **({"result": result} if result is not None else {}),
                **({"error": error} if error else {}),
            },
        )


# ---------- Caltrain Functions ----------
@st.cache_resource(ttl="60s")
def ping_train() -> dict:
    response, _ = _vehicle_monitoring_request()
    if response.status_code != 200:
        return False

    decoded_content = response.content.decode("utf-8-sig")
    data = json.loads(decoded_content)

    if data["Siri"]["ServiceDelivery"]["VehicleMonitoringDelivery"].get("VehicleActivity") is None:
        return False
    return data


@st.cache_resource(ttl="60s")
def ping_service_alerts() -> list:
    return get_service_alerts()


def create_caltrain_dfs(data: dict) -> pd.DataFrame:
    trains = []

    for train in data["Siri"]["ServiceDelivery"]["VehicleMonitoringDelivery"]["VehicleActivity"]:
        train_obj = train["MonitoredVehicleJourney"]

        if train_obj.get("OnwardCalls") is None:
            continue

        next_stop_df = pd.DataFrame(
            [
                [
                    train_obj["MonitoredCall"]["StopPointName"],
                    train_obj["MonitoredCall"]["StopPointRef"],
                    train_obj["MonitoredCall"]["AimedArrivalTime"],
                    train_obj["MonitoredCall"]["ExpectedArrivalTime"],
                    train_obj["MonitoredCall"]["AimedDepartureTime"],
                ]
            ],
            columns=["stop_name", "stop_id", "aimed_arrival_time",
                     "expected_arrival_time", "AimedDepartureTime"],
        )

        destinations_df = pd.DataFrame(
            [
                [
                    stop["StopPointName"],
                    stop["StopPointRef"],
                    stop["AimedArrivalTime"],
                    stop["ExpectedArrivalTime"],
                    stop["AimedDepartureTime"]
                ]
                for stop in train_obj["OnwardCalls"]["OnwardCall"]
            ],
            columns=["stop_name", "stop_id", "aimed_arrival_time",
                     "expected_arrival_time", "AimedDepartureTime"],
        )

        destinations_df = pd.concat([next_stop_df, destinations_df])
        destinations_df["id"] = train_obj["VehicleRef"]
        destinations_df["origin"] = train_obj["OriginName"]
        destinations_df["origin_id"] = train_obj["OriginRef"]
        destinations_df["direction"] = train_obj["DirectionRef"] + "B"
        destinations_df["line_type"] = train_obj["PublishedLineName"]
        destinations_df["destination"] = train_obj["DestinationName"]
        destinations_df["train_longitude"] = train_obj["VehicleLocation"]["Longitude"]
        destinations_df["train_latitude"] = train_obj["VehicleLocation"]["Latitude"]
        destinations_df["stops_away"] = destinations_df.index

        trains.append(destinations_df)

    trains_df = pd.concat(trains)

    trains_df["aimed_arrival_time"] = pd.to_datetime(trains_df["aimed_arrival_time"])
    trains_df["expected_arrival_time"] = pd.to_datetime(trains_df["expected_arrival_time"])
    trains_df["AimedDepartureTime"] = pd.to_datetime(trains_df["AimedDepartureTime"])
    trains_df["train_longitude"] = trains_df["train_longitude"].astype(float)
    trains_df["train_latitude"] = trains_df["train_latitude"].astype(float)
    trains_df["stop_id"] = trains_df["stop_id"].astype(float)
    trains_df["origin_id"] = trains_df["origin_id"].astype(float)

    stop_ids = pd.read_csv(str(BASE_DIR / "stop_ids.csv"))

    sb_trains_df = pd.merge(trains_df, stop_ids, left_on="stop_id",
                            right_on="stop1", how="inner")
    nb_trains_df = pd.merge(trains_df, stop_ids, left_on="stop_id",
                            right_on="stop2", how="inner")
    trains_df = pd.concat([sb_trains_df, nb_trains_df])

    trains_df["distance"] = trains_df.apply(
        lambda x: geodesic((x["train_latitude"], x["train_longitude"]),
                           (x["lat"], x["lon"])).miles,
        axis=1,
    )
    trains_df["distance"] = trains_df["distance"].round(1).astype("str") + " mi"

    trains_df["Departure Time"] = trains_df["expected_arrival_time"]
    trains_df["Scheduled Time"] = trains_df["aimed_arrival_time"]
    trains_df["Current Time"] = dt.datetime.now(pytz.timezone("UTC"))
    trains_df["ETA"] = trains_df["Departure Time"] - trains_df["Current Time"]
    trains_df["ScheduledETA"] = trains_df["Scheduled Time"] - trains_df["Current Time"]
    trains_df["AimedDepartureTimeETA"] = trains_df["AimedDepartureTime"] - trains_df["Current Time"]

    trains_df["Train #"] = trains_df["id"]
    trains_df["Direction"] = trains_df["direction"]

    return trains_df


def clean_up_df(data: pd.DataFrame) -> pd.DataFrame:
    data["ETA"] = data["ETA"].apply(lambda x: int(x.total_seconds() / 60))
    data["ETA_COMPARE"] = data["ETA"]
    data["ETA"] = data["ETA"].astype(str) + " min"

    data["ScheduledETA"] = data["ScheduledETA"].apply(lambda x: int(x.total_seconds() / 60))
    data["ScheduledETA_COMPARE"] = data["ScheduledETA"]
    data["ScheduledETA"] = data["ScheduledETA"].astype(str) + " min"

    data["AimedDepartureTimeETA"] = data["AimedDepartureTimeETA"].apply(
        lambda x: int(x.total_seconds() / 60))
    data["AimedDepartureTimeETA"] = data["AimedDepartureTimeETA"].astype(str) + " min"

    data["API Time"] = data.apply(
        lambda row: f"{row['Departure Time']} // Train in {row['ETA']}", axis=1)
    data["Scheduled Time"] = data.apply(
        lambda row: f"{row['Departure Time']} // Train in {row['ScheduledETA']}", axis=1)
    data["AimedDepartureTime"] = data.apply(
        lambda row: f"{row['AimedDepartureTime']} // Train in {row['AimedDepartureTimeETA']}"
        + (f" · +{int(row['ETA_COMPARE'] - row['ScheduledETA_COMPARE'])} min DELAYED"
           if row["ETA_COMPARE"] > row["ScheduledETA_COMPARE"] + 1 else ""),
        axis=1)

    data = data[["Train #", "API Time", "AimedDepartureTime", "stopsaway2"]]
    data.columns = ["Train #", "API Arrival", "Scheduled Depature", "Stops Away"]

    data = data.T
    data.columns = data.iloc[0]
    data = data.drop(data.index[0])
    return data


def apply_cell_style(table, style_func, subset):
    if hasattr(table, "map"):
        return table.map(style_func, subset=subset)
    return table.applymap(style_func, subset=subset)


def style_caltrain_table(data: pd.DataFrame):
    table = clean_up_df(data).style

    def style_api_arrival_cell(value):
        match = re.search(r"Train in (-?\d+) min", str(value))
        if not match:
            return ""
        minutes = int(match.group(1))
        if minutes < 6:
            return "background-color: #dc2626; color: #ffffff; font-weight: 700;"
        if minutes <= 9:
            return "background-color: #22c55e; color: #111827; font-weight: 700;" 
        return "background-color: #facc15; color: #ffffff; font-weight: 700;"

    def style_scheduled_dep_cell(value):
        if "DELAYED" in str(value):
            return "background-color: #dc2626; color: #ffffff; font-weight: 700;"
        return ""

    table = apply_cell_style(
        table,
        style_api_arrival_cell,
        pd.IndexSlice["API Arrival", :],
    )
    return apply_cell_style(
        table,
        style_scheduled_dep_cell,
        pd.IndexSlice["Scheduled Depature", :],
    )


now = dt.datetime.now(PACIFIC)
# Initialize session state for calendar selection
if "selected_calendars" not in st.session_state:
    st.session_state.selected_calendars = ["primary"]

if "auto_refresh_interval" not in st.session_state:
    st.session_state.auto_refresh_interval = 60  # Default 60 seconds (1 minute)

if "credential_refresh_in_progress" not in st.session_state:
    st.session_state.credential_refresh_in_progress = False

now = dt.datetime.now(PACIFIC)
time_text = now.strftime("%I:%M %p").lstrip("0")
date_text = now.strftime("%a, %b %d")

# ---------- Settings in Modal ----------
with st.expander("⚙️ Settings", expanded=False):
    st.markdown("### Caltrain Settings")
    caltrain_stations = pd.read_csv(str(BASE_DIR / "stop_ids.csv"))
    chosen_station = st.selectbox("Choose Origin Station",
                                  caltrain_stations["stopname"], index=8)

    chosen_destination = st.selectbox("Choose Destination Station",
                                      ["--"] + caltrain_stations["stopname"].tolist(),
                                      index=0)

    display = st.radio(
        "Show trains",
        ["Live", "Scheduled"],
        horizontal=True,
        help="Live shows only trains that have already left the station",
    )
    
    st.markdown("### Calendar Settings")

    # Show re-auth button if credentials are configured
    credentials_path = BASE_DIR / "credentials.json"
    if credentials_path.exists():
        if st.button("🔑 Refresh Google Calendar Token", use_container_width=True):
            st.session_state.credential_refresh_in_progress = True
            with st.spinner("Re-authenticating with Google Calendar..."):
                success, message = force_reauth_calendar()
                st.session_state.credential_refresh_in_progress = False
                if success:
                    st.success(message)
                    st.cache_resource.clear()
                    st.rerun()
                else:
                    st.error(message)

    with st.spinner("Loading calendars..."):
        calendars = get_calendar_list()
    if calendars:
        calendar_options = {cal["id"]: cal["summary"] for cal in calendars}
        # Find the actual primary calendar ID
        primary_id = None
        for cal in calendars:
            if cal.get("primary") or cal.get("id") == "primary":
                primary_id = cal["id"]
                break

        # Filter default to only include valid calendar IDs
        valid_defaults = [cal_id for cal_id in st.session_state.selected_calendars if cal_id in calendar_options]
        # Ensure primary is always in the defaults
        if primary_id and primary_id not in valid_defaults:
            valid_defaults.append(primary_id)
        if not valid_defaults:
            valid_defaults = [primary_id] if primary_id else [list(calendar_options.keys())[0]]

        # Get user selection
        selected = st.multiselect(
            "Select calendars to display",
            options=list(calendar_options.keys()),
            format_func=lambda x: calendar_options.get(x, x),
            default=valid_defaults,
        )

        # Always include primary in the final selection
        if primary_id:
            if primary_id not in selected:
                selected.append(primary_id)
            st.session_state.selected_calendars = selected
        else:
            st.session_state.selected_calendars = selected
    else:
        st.warning("Could not load calendar list. Using primary calendar.")
        st.session_state.selected_calendars = ["primary"]
    
    st.markdown("---")
    st.markdown("### General Settings")
    st.session_state.auto_refresh_interval = st.number_input(
        "Auto-refresh interval (seconds)",
        min_value=10,
        max_value=300,
        value=st.session_state.auto_refresh_interval,
        step=10,
        help="Automatically refresh calendar and train data every N seconds"
    )
    
    if st.button("🔄 Refresh Now", use_container_width=True):
        st.rerun()

# Set up auto-refresh (disabled during credential refresh)
if not st.session_state.credential_refresh_in_progress:
    st_autorefresh(interval=st.session_state.auto_refresh_interval * 1000, key="data_refresh")

left, right = st.columns([1.15, 1], gap="medium")
with left:
    st.markdown('<div class="panel-title">▦ Upcoming Events</div><div class="panel-subtitle">GOOGLE CALENDAR · LOCAL TIME</div>', unsafe_allow_html=True)
    with st.spinner("Loading calendar…"):
        events, error = get_calendar_events(st.session_state.selected_calendars)
    if error:
        st.warning(error)
        st.caption("Calendar events will appear here after setup. Your transit panel can still run independently.")
    elif not events:
        st.markdown('<div class="empty">Nothing scheduled in the next week. Enjoy the breathing room.</div>', unsafe_allow_html=True)
    else:
        unique_events = []
        seen_event_keys = set()
        for event in events:
            key = calendar_event_key(event)
            if key not in seen_event_keys:
                seen_event_keys.add(key)
                unique_events.append(event)
        events = unique_events

        # Filter to show only upcoming events in the next week
        now = dt.datetime.now(PACIFIC)
        week_later = now + dt.timedelta(days=7)
        upcoming_events = []
        all_day_events = []
        for event in events:
            start = event.get("start", {})
            end = event.get("end", {})
            if "dateTime" in start:
                event_start = dt.datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone(PACIFIC)
                event_end = dt.datetime.fromisoformat(end["dateTime"].replace("Z", "+00:00")).astimezone(PACIFIC) if "dateTime" in end else event_start
                # Include events that are currently happening or upcoming
                if (event_start <= now <= event_end) or (now <= event_start <= week_later):
                    upcoming_events.append((event_start, event))
            else:
                # All-day events - collect separately
                all_day_events.append(event)
        
        # Sort by start time
        upcoming_events.sort(key=lambda x: x[0])

        today = now.date()
        tomorrow = today + dt.timedelta(days=1)
        all_day_events_by_day = {today: [], tomorrow: []}

        for event in all_day_events:
            try:
                start_date, end_date = all_day_event_dates(event)
            except (KeyError, TypeError, ValueError):
                continue
            for day in (today, tomorrow):
                if start_date <= day < end_date:
                    all_day_events_by_day[day].append(event)

        for day_events in all_day_events_by_day.values():
            day_events.sort(key=lambda e: e.get("start", {}).get("date", ""))

        event_html = []

        all_day_sections = []
        if all_day_events_by_day[today]:
            today_titles = [
                f"<strong>{html.escape(e.get('summary', 'Untitled'))}</strong>"
                for e in all_day_events_by_day[today]
            ]
            all_day_sections.append(f"Today: {', '.join(today_titles)}")
        if all_day_events_by_day[tomorrow]:
            tomorrow_titles = [
                html.escape(e.get("summary", "Untitled"))
                for e in all_day_events_by_day[tomorrow]
            ]
            all_day_sections.append(f"Tomorrow: {', '.join(tomorrow_titles)}")

        if all_day_sections:
            color = "#60a5fa"
            all_day_text = "<br>".join(all_day_sections)
            event_html.append(f'<div class="event"><div class="event-time">All day</div><div class="event-bar" style="background:{color}"></div><div><div class="event-name">All-day events</div><div class="event-meta">{all_day_text}</div></div></div>')

        # Add timed events with date and time
        first_start_time = None
        for i, (event_start, event) in enumerate(upcoming_events):
            start_text, end_text = event_time(event)
            # Add date to time display
            date_str = event_start.strftime("%a, %b %d")
            title = html.escape(event.get("summary", "Untitled event"))
            location = html.escape(event.get("location", ""))
            
            # Check if event is currently happening
            end = event.get("end", {})
            event_end = dt.datetime.fromisoformat(end["dateTime"].replace("Z", "+00:00")).astimezone(PACIFIC) if "dateTime" in end else event_start
            is_current = event_start <= now <= event_end
            
            if is_current:
                full_time_text = f"{date_str} · Now – {end_text}"
                description = f"Now – {end_text}"
            else:
                full_time_text = f"{date_str} · {start_text}"
                description = f"{full_time_text} – {end_text}" if start_text != "All day" else "All day event"
            
            if location:
                description += " · " + location
            color = ["#34d399", "#a78bfa", "#fbbf24", "#f472b6", "#60a5fa"][i % 5]
            
            # Mark currently happening events and the first upcoming event as next events (only if same day)
            if is_current:
                is_next_event = True
            elif start_text != "All day":
                if first_start_time is None:
                    first_start_time = event_start
                is_next_event = event_start == first_start_time and event_start.date() == now.date()
            else:
                is_next_event = False
            
            event_class = "event next-event" if is_next_event else "event"
            
            event_html.append(f'<div class="{event_class}"><div class="event-time">{html.escape(full_time_text)}</div><div class="event-bar" style="background:{color}"></div><div><div class="event-name">{title}</div><div class="event-meta">{html.escape(description)}</div></div></div>')
        st.markdown("".join(event_html), unsafe_allow_html=True)
    st.caption("Calendar data is read-only. Manage or edit events in Google Calendar.")

with right:
    st.markdown('<div class="panel-subtitle">LIVE GTFS / 511 DATA</div>', unsafe_allow_html=True)

    # Fetch API data
    API_RESPONSE_DATA = ping_train()

    if display == "Scheduled":
        render_status_with_stopwatch(st.warning, "📆 Pulling the current schedule from the Caltrain website...")

        if chosen_destination != "--" and chosen_destination != chosen_station:
            if is_northbound(chosen_station, chosen_destination):
                caltrain_data = get_schedule("northbound", chosen_station, chosen_destination)
            else:
                caltrain_data = get_schedule("southbound", chosen_station, chosen_destination)
        else:
            caltrain_data = pd.concat([
                get_schedule("northbound", chosen_station, chosen_destination),
                get_schedule("southbound", chosen_station, chosen_destination)
            ])

        caltrain_data = caltrain_data.sort_values(by=["ETA"])
        caltrain_data["Train #"] = caltrain_data["Train #"].map(
            lambda c: f"{assign_train_type(c)}-{c}")

        # NORTHBOUND
        st.subheader(f"Northbound Trains - {date_text} · {time_text}")
        nb_data = caltrain_data.query("Direction == 'NB'").drop("Direction", axis=1)
        nb_data = nb_data.T
        nb_data.columns = nb_data.iloc[0]
        st.dataframe(nb_data.drop(nb_data.index[0]), use_container_width=True)

        # SOUTHBOUND
        st.subheader(f"Southbound Trains - {date_text} · {time_text}")
        sb_data = caltrain_data.query("Direction == 'SB'").drop("Direction", axis=1)
        sb_data = sb_data.T
        sb_data.columns = sb_data.iloc[0]
        st.dataframe(sb_data.drop(sb_data.index[0]), use_container_width=True)

    else:
        if API_RESPONSE_DATA is False:
            render_status_with_stopwatch(st.warning, "⚠️ Live API unavailable. Falling back to scheduled data from Caltrain website.")
            # Fallback to scheduled data
            if chosen_destination != "--" and chosen_destination != chosen_station:
                if is_northbound(chosen_station, chosen_destination):
                    caltrain_data = get_schedule("northbound", chosen_station, chosen_destination)
                else:
                    caltrain_data = get_schedule("southbound", chosen_station, chosen_destination)
            else:
                caltrain_data = pd.concat([
                    get_schedule("northbound", chosen_station, chosen_destination),
                    get_schedule("southbound", chosen_station, chosen_destination)
                ])

            caltrain_data = caltrain_data.sort_values(by=["ETA"])
            caltrain_data["Train #"] = caltrain_data["Train #"].map(
                lambda c: f"{assign_train_type(c)}-{c}")

            # NORTHBOUND
            st.subheader(f"Northbound Trains - {date_text} · {time_text}")
            nb_data = caltrain_data.query("Direction == 'NB'").drop("Direction", axis=1)
            nb_data = nb_data.T
            nb_data.columns = nb_data.iloc[0]
            st.dataframe(nb_data.drop(nb_data.index[0]), use_container_width=True)

            # SOUTHBOUND
            st.subheader(f"Southbound Trains - {date_text} · {time_text}")
            sb_data = caltrain_data.query("Direction == 'SB'").drop("Direction", axis=1)
            sb_data = sb_data.T
            sb_data.columns = sb_data.iloc[0]
            st.dataframe(sb_data.drop(sb_data.index[0]), use_container_width=True)
        else:
            api_live_responsetime = API_RESPONSE_DATA["Siri"]["ServiceDelivery"]["ResponseTimestamp"]
            api_live_responsetime_dt = dt.datetime.strptime(api_live_responsetime, '%Y-%m-%dT%H:%M:%SZ') \
                .replace(tzinfo=pytz.utc) \
                .astimezone(pytz.timezone('US/Pacific'))
            api_live_responsetime = api_live_responsetime_dt.strftime('%I:%M %p')

            current_time_dt = dt.datetime.now(pytz.timezone("US/Pacific"))
            api_hi_time = current_time_dt + dt.timedelta(seconds=90)
            api_lo_time = current_time_dt - dt.timedelta(seconds=90)

            if api_live_responsetime_dt < api_hi_time and api_live_responsetime_dt > api_lo_time:
                render_status_with_stopwatch(st.info, f"✅ Caltrain API is up 🚂 (API Time: {api_live_responsetime})")
            else:
                render_status_with_stopwatch(st.error, f"❌ Caltrain API Time is off by {api_live_responsetime_dt - current_time_dt} minutes")

            caltrain_data = create_caltrain_dfs(API_RESPONSE_DATA)
            caltrain_data["Train Type"] = caltrain_data["Train #"].apply(assign_train_type)
            caltrain_data["Train #"] = caltrain_data["Train #"].map(
                lambda c: f"{assign_train_type(c)}-{c}")

            caltrain_data["Departure Time"] = pd.to_datetime(
                caltrain_data["Departure Time"]).dt.tz_convert("US/Pacific").dt.strftime("%I:%M %p")
            caltrain_data["Scheduled Time"] = pd.to_datetime(
                caltrain_data["Scheduled Time"]).dt.tz_convert("US/Pacific").dt.strftime("%I:%M %p")
            caltrain_data["AimedDepartureTime"] = pd.to_datetime(
                caltrain_data["AimedDepartureTime"]).dt.tz_convert("US/Pacific").dt.strftime("%I:%M %p")

            caltrain_data = caltrain_data.reset_index(drop=True)

            idx = (caltrain_data
                   .sort_values(["id", "aimed_arrival_time"])
                   .groupby("id")
                   .head(1)
                   .index)

            first_stops = caltrain_data.loc[idx, ["id", "stop_name"]].drop_duplicates().set_index("id")["stop_name"]
            caltrain_data["stopsaway2"] = caltrain_data["id"].map(first_stops)
            caltrain_data["stopsaway2"] = caltrain_data["stopsaway2"].astype(str).str.replace(
                r'\s*Caltrain Station\s+(Northbound|Southbound)\s*$',
                '', regex=True
            ).str.strip()
            caltrain_data["stopsaway2"] = (
                caltrain_data["stops_away"].astype(str)
                + " // " + caltrain_data["stopsaway2"]
                + " // " + caltrain_data["distance"]
            )

            valid_destinations = ["San Francisco", "Tamien", "San Jose Diridon"]

            if chosen_destination not in ["--"] + valid_destinations:
                dest_ids = caltrain_data[caltrain_data["stopname"] == chosen_destination]["id"]
                caltrain_data = caltrain_data[caltrain_data["id"].isin(dest_ids)]

            if chosen_destination != "--" and chosen_destination != chosen_station:
                if is_northbound(chosen_station, chosen_destination):
                    caltrain_data = caltrain_data.query("direction == 'NB'")
                else:
                    caltrain_data = caltrain_data.query("direction == 'SB'")

            # NORTHBOUND
            st.subheader(f"Northbound Trains - {date_text} · {time_text}")
            nb_trains = caltrain_data.query("Direction == 'NB'").drop("Direction", axis=1)
            nb_trains = nb_trains[nb_trains["stopname"] == chosen_station].sort_values("ETA")

            if nb_trains.empty:
                st.info("No trains northbound.")
            else:
                st.dataframe(style_caltrain_table(nb_trains), use_container_width=True)

            # SOUTHBOUND
            st.subheader(f"Southbound Trains - {date_text} · {time_text}")
            sb_trains = caltrain_data.query("direction == 'SB'").drop("direction", axis=1)
            sb_trains = sb_trains[sb_trains["stopname"] == chosen_station].sort_values("ETA")

            if sb_trains.empty:
                st.info("No trains southbound.")
            else:
                st.dataframe(style_caltrain_table(sb_trains), use_container_width=True)

    service_alerts = ping_service_alerts()
    service_alerts.sort(key=lambda a: (a.get("is_accessibility", False), -(a.get("severity") or 1)))
    if service_alerts:
        severity_meta = {
            1: ("ℹ️", "#60a5fa", "Information"),
            2: ("⚠️", "#fbbf24", "Warning"),
        }
        alert_html = []
        for alert in service_alerts:
            if alert.get("is_accessibility"):
                icon, color = "♿", "#fbbf24"
            else:
                icon, color, _ = severity_meta.get(alert["severity"], ("🚨", "#ef4444", "Severe"))
            status = "Active now" if alert["is_active"] else "Upcoming"
            times = []
            if alert["start"]:
                times.append(alert["start"].astimezone(PACIFIC).strftime("%b %d, %I:%M %p"))
            if alert["end"]:
                times.append("→ " + alert["end"].astimezone(PACIFIC).strftime("%b %d, %I:%M %p"))
            time_text = " · ".join(times) if times else "No scheduled end"
            desc = html.escape(alert["description"]) if alert["description"] else ""
            desc_html = f'<div class="alert-desc">{desc}</div>' if desc else ""
            alert_html.append(
                f'<div class="alert-card"><div class="alert-icon" style="color:{color}">{icon}</div>'
                f'<div style="flex:1"><div class="alert-title">{html.escape(alert["header"])}</div>'
                f'{desc_html}'
                f'<div class="alert-time">{html.escape(status)} · {html.escape(time_text)}</div></div></div>'
            )
        st.markdown("".join(alert_html), unsafe_allow_html=True)
    else:
        st.markdown('<div class="empty">No active service alerts for Caltrain.</div>', unsafe_allow_html=True)

st.markdown("<div style='text-align:center;color:#64748b;font-size:11px;margin-top:12px'>Local dashboard · Calendar refreshes when the page reruns · Transit refresh follows your existing app</div>", unsafe_allow_html=True)
