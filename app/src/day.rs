//! Calendar arithmetic on days since 1970, so nothing here depends on a clock.

use crate::strings as s;
use gtk::glib;

pub type Day = i64;

pub fn from_civil(y: i64, m: i64, d: i64) -> Day {
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let doy = (153 * ((m + 9) % 12) + 2) / 5 + d - 1;
    era * 146097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719468
}

/// (year, month, day of the month)
pub fn civil(day: Day) -> (i64, usize, i64) {
    let z = day + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(m <= 2), m as usize, doy - (153 * mp + 2) / 5 + 1)
}

/// Monday is 0.
pub fn weekday(day: Day) -> usize {
    (day + 3).rem_euclid(7) as usize
}

/// "2026-12-30"
pub fn parse(text: &str) -> Option<Day> {
    let mut p = text.splitn(3, '-').map(|n| n.parse::<i64>().ok());
    Some(from_civil(p.next()??, p.next()??, p.next()??))
}

/// The Monday of an ISO week such as "2026-W53".
pub fn week_start(text: &str) -> Option<Day> {
    let (y, w) = text.split_once("-W")?;
    let jan4 = from_civil(y.parse().ok()?, 1, 4);
    Some(jan4 - weekday(jan4) as i64 + (w.parse::<i64>().ok()? - 1) * 7)
}

pub fn short(day: Day) -> String {
    let (_, m, d) = civil(day);
    s::date(d, m)
}

pub fn long(day: Day) -> String {
    let (_, m, d) = civil(day);
    s::date_long(weekday(day), d, m)
}

/// (day, "14:05") of a unix time, here.
pub fn local(at: f64) -> Option<(Day, String)> {
    let t = glib::DateTime::from_unix_local(at as i64).ok()?;
    let day = from_civil(t.year() as i64, t.month() as i64, t.day_of_month() as i64);
    Some((day, format!("{:02}:{:02}", t.hour(), t.minute())))
}

pub fn today() -> Day {
    glib::DateTime::now_local()
        .map(|t| from_civil(t.year() as i64, t.month() as i64, t.day_of_month() as i64))
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days_and_weeks() {
        assert_eq!(from_civil(1970, 1, 1), 0);
        assert_eq!(weekday(0), 3);
        for day in [-1, 0, 58, 59, 60, 19782, 20817] {
            let (y, m, d) = civil(day);
            assert_eq!(from_civil(y, m as i64, d), day);
        }
        assert_eq!(week_start("2026-W01"), parse("2025-12-29"));
        assert_eq!(week_start("2026-W53"), parse("2026-12-28"));
    }
}
