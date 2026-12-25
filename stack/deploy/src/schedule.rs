// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! Google Cloud Scheduler: an HTTP job JSON for the Cloud Scheduler REST v1
//! API (`projects.locations.jobs.create`).
//!
//! Owns: `Schedule`, `ScheduleError`, and `cloud_scheduler_json`. Every string
//! field is validated before formatting so no value holds quotes, backslashes
//! or control characters; `retryConfig` sits at the top level of the job
//! object beside `httpTarget`, per the v1 Job schema.

/// Why a schedule was refused.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ScheduleError {
    /// Not a DNS label: 1 to 63 of `a-z`, `0-9` and `-`, starting with a
    /// letter and not ending with `-`.
    BadName(String),
    /// A project ID outside `a-z`, `0-9` and `-` (6 to 30 chars, starting with
    /// a letter and not ending with `-`).
    BadProject(String),
    /// Not a 5-field cron expression of ASCII digits and `*/,-`.
    BadCron(String),
    /// Not an `https://` URL without spaces, quotes, backslashes or controls.
    BadUrl(String),
    /// Not the email of a service account, `NAME@PROJECT.iam.gserviceaccount.com`.
    BadServiceAccount(String),
    /// Not one of `GET`, `POST` or `PUT`.
    BadMethod(String),
    /// A region outside `a-z`, `0-9` and `-`.
    BadRegion(String),
    /// A time zone outside `A-Za-z0-9_/+-.`.
    BadTimeZone(String),
    /// More retries than the service takes (Cloud Scheduler: 5, EventBridge
    /// Scheduler: 185).
    BadRetries(u32),
    /// Not an ARN of AWS.
    BadArn(String),
}

/// A scheduled HTTP job description.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Schedule {
    pub(crate) name: String,
    pub(crate) project: String,
    pub(crate) cron: String,
    pub(crate) target_url: String,
    pub(crate) method: String,
    pub(crate) region: String,
    pub(crate) timezone: String,
    pub(crate) retries: u32,
    pub(crate) oidc: Option<String>,
}

fn is_label(s: &str, min: usize, max: usize) -> bool {
    let b = s.as_bytes();
    b.len() >= min
        && b.len() <= max
        && b[0].is_ascii_lowercase()
        && b[b.len() - 1] != b'-'
        && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'-')
}

fn is_cron(cron: &str) -> bool {
    let parts: Vec<&str> = cron.split(' ').collect();
    parts.len() == 5
        && parts.iter().all(|p| {
            !p.is_empty()
                && p.len() <= 32
                && p.bytes()
                    .all(|b| b.is_ascii_digit() || matches!(b, b'*' | b'/' | b',' | b'-'))
        })
}

fn is_https_url(url: &str) -> bool {
    let Some(rest) = url.strip_prefix("https://") else {
        return false;
    };
    !rest.is_empty()
        && url.len() <= 2048
        && rest.bytes().all(|b| b > 0x20 && b < 0x7f && b != b'"' && b != b'\\')
}

impl Schedule {
    /// Creates a scheduled job calling `target_url` with `POST` on `cron`
    /// (5-field UNIX cron) in `us-central1` / `UTC` with 3 retries.
    pub fn new(
        name: &str,
        project: &str,
        cron: &str,
        target_url: &str,
    ) -> Result<Schedule, ScheduleError> {
        if !is_label(name, 1, 63) {
            return Err(ScheduleError::BadName(name.to_string()));
        }
        if !is_label(project, 6, 30) {
            return Err(ScheduleError::BadProject(project.to_string()));
        }
        if !is_cron(cron) {
            return Err(ScheduleError::BadCron(cron.to_string()));
        }
        if !is_https_url(target_url) {
            return Err(ScheduleError::BadUrl(target_url.to_string()));
        }
        Ok(Schedule {
            name: name.to_string(),
            project: project.to_string(),
            cron: cron.to_string(),
            target_url: target_url.to_string(),
            method: "POST".to_string(),
            region: "us-central1".to_string(),
            timezone: "UTC".to_string(),
            retries: 3,
            oidc: None,
        })
    }

    pub fn method(mut self, method: &str) -> Result<Schedule, ScheduleError> {
        if !matches!(method, "GET" | "POST" | "PUT") {
            return Err(ScheduleError::BadMethod(method.to_string()));
        }
        self.method = method.to_string();
        Ok(self)
    }

    /// Calls the URL with an identity token of this service account, which a
    /// private Cloud Run service asks for: the account needs `roles/run.invoker`
    /// on it. The token is for the URL's host, the service's own address.
    pub fn oidc(mut self, account: &str) -> Result<Schedule, ScheduleError> {
        let fine = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'-' | b'.'));
        let ok = account.split_once('@').is_some_and(|(name, domain)| fine(name) && fine(domain) && domain.ends_with(".gserviceaccount.com"));
        if !ok {
            return Err(ScheduleError::BadServiceAccount(account.to_string()));
        }
        self.oidc = Some(account.to_string());
        Ok(self)
    }

    pub fn region(mut self, region: &str) -> Result<Schedule, ScheduleError> {
        if region.is_empty()
            || !region
                .chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
        {
            return Err(ScheduleError::BadRegion(region.to_string()));
        }
        self.region = region.to_string();
        Ok(self)
    }

    pub fn timezone(mut self, tz: &str) -> Result<Schedule, ScheduleError> {
        let fine = |c: char| c.is_ascii_alphanumeric() || "_/+-. ".trim().contains(c);
        if tz.is_empty() || tz.len() > 64 || !tz.chars().all(fine) {
            return Err(ScheduleError::BadTimeZone(tz.to_string()));
        }
        self.timezone = tz.to_string();
        Ok(self)
    }

    pub fn retries(mut self, retries: u32) -> Result<Schedule, ScheduleError> {
        if retries > 5 {
            return Err(ScheduleError::BadRetries(retries));
        }
        self.retries = retries;
        Ok(self)
    }
}

/// Google Cloud Scheduler REST v1 Job JSON (`projects.locations.jobs.create`).
pub fn cloud_scheduler_json(s: &Schedule) -> String {
    // The audience is the URL up to its path: Cloud Run refuses one with a path.
    let token = match &s.oidc {
        Some(account) => {
            let host = s.target_url["https://".len()..].split(['/', '?', '#']).next().unwrap_or_default();
            format!(",\n    \"oidcToken\": {{\n      \"serviceAccountEmail\": \"{account}\",\n      \"audience\": \"https://{host}\"\n    }}")
        }
        None => String::new(),
    };
    format!(
        "{{\n\
         \x20 \"name\": \"projects/{project}/locations/{region}/jobs/{name}\",\n\
         \x20 \"schedule\": \"{cron}\",\n\
         \x20 \"timeZone\": \"{tz}\",\n\
         \x20 \"httpTarget\": {{\n\
         \x20   \"uri\": \"{url}\",\n\
         \x20   \"httpMethod\": \"{method}\"{token}\n\
         \x20 }},\n\
         \x20 \"retryConfig\": {{\n\
         \x20   \"retryCount\": {retries}\n\
         \x20 }}\n\
         }}\n",
        project = s.project,
        region = s.region,
        name = s.name,
        cron = s.cron,
        tz = s.timezone,
        url = s.target_url,
        method = s.method,
        retries = s.retries,
    )
}
