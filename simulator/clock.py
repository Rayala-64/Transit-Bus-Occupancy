"""Local service hours for Bengaluru. India observes UTC+05:30 year-round."""

from datetime import timedelta, timezone

BENGALURU = timezone(timedelta(hours=5, minutes=30), "IST")
