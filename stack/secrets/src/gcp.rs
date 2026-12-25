//! Google Cloud Secret Manager client.
//!
//! Owns: `GcpConfig` and `GcpClient`, implementing `access_secret_version`
//! (`GET /v1/projects/{project}/secrets/{name}/versions/{version}:access`)
//! with Bearer authentication, Base64 decoding of `payload.data` and a check of
//! `payload.dataCrc32c`.

use crate::base64;
use crate::error::Error;
use crate::secret::{validate_endpoint, validate_segment, validate_token, SecretValue};
use crate::send_request;
use client::request::Request;
use client::Options;
use std::fmt;
use std::sync::Arc;

/// Gives the value of `Authorization` for the next request.
type Source = Arc<dyn Fn() -> Option<String> + Send + Sync>;

/// Connection and authentication settings for Google Cloud Secret Manager.
#[derive(Clone)]
pub struct GcpConfig {
    /// Endpoint URL (`"https://secretmanager.googleapis.com"` or loopback `"http://127.0.0.1:8080"`).
    pub endpoint: String,
    /// Google Cloud project ID or number.
    pub project: String,
    /// OAuth 2.0 Bearer access token. Never printed in `Debug`.
    bearer_token: String,
    /// Used in place of `bearer_token` if set.
    source: Option<Source>,
}

impl GcpConfig {
    pub fn new(endpoint: &str, project: &str, bearer_token: &str) -> GcpConfig {
        GcpConfig {
            endpoint: endpoint.to_string(),
            project: project.to_string(),
            bearer_token: bearer_token.to_string(),
            source: None,
        }
    }

    /// With a token that is renewed: before each request `authorization` gives the value of the `Authorization`
    /// header, or `None` if it can get none. With `google::token::Tokens`:
    /// `move || tokens.get().ok().map(|token| token.header())`.
    pub fn renewed(
        endpoint: &str,
        project: &str,
        authorization: impl Fn() -> Option<String> + Send + Sync + 'static,
    ) -> GcpConfig {
        GcpConfig { source: Some(Arc::new(authorization)), ..GcpConfig::new(endpoint, project, "") }
    }

    fn authorization(&self) -> Result<String, Error> {
        match &self.source {
            None => {
                validate_token(&self.bearer_token)?;
                Ok(format!("Bearer {}", self.bearer_token))
            }
            Some(source) => {
                let value = source().ok_or(Error::Client("no access token"))?;
                validate_token(&value)?;
                Ok(value)
            }
        }
    }
}

impl fmt::Debug for GcpConfig {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("GcpConfig")
            .field("endpoint", &self.endpoint)
            .field("project", &self.project)
            .field("bearer_token", &"[redacted]")
            .finish()
    }
}

/// Client for Google Cloud Secret Manager.
#[derive(Debug)]
pub struct GcpClient {
    config: GcpConfig,
    options: Options,
}

impl GcpClient {
    pub fn new(config: GcpConfig) -> GcpClient {
        GcpClient { config, options: Options::default() }
    }

    pub fn with_options(config: GcpConfig, options: Options) -> GcpClient {
        GcpClient { config, options }
    }

    /// Reads a secret version via
    /// `GET /v1/projects/{project}/secrets/{name}/versions/{version}:access`.
    pub fn access_secret_version(&self, name: &str, version: &str) -> Result<SecretValue, Error> {
        validate_endpoint(&self.config.endpoint)?;
        validate_segment(&self.config.project, "project")?;
        validate_segment(name, "secret name")?;
        validate_segment(version, "secret version")?;
        let auth = self.config.authorization()?;

        let url = format!(
            "{}/v1/projects/{}/secrets/{}/versions/{}:access",
            self.config.endpoint, self.config.project, name, version
        );
        let request = Request::new("GET", &url)
            .map_err(|_| Error::BadInput("could not build GCP request URL"))?
            .header("Authorization", &auth)
            .map_err(|_| Error::BadInput("invalid Authorization header"))?;

        let response = send_request(&request, &self.options)?;
        let text = std::str::from_utf8(&response.body)
            .map_err(|_| Error::Json("response body is not valid UTF-8"))?;
        let doc = json::decode(text).map_err(|_| Error::Json("malformed JSON response"))?;
        let encoded = doc
            .get("payload")
            .and_then(|p| p.get("data"))
            .and_then(|d| d.as_str())
            .ok_or(Error::Json("missing payload.data string"))?;
        let decoded = base64::decode(encoded)?;
        // An `int64`, which JSON spells as a string. The service keeps one for every version that it was given.
        if let Some(sum) = doc.get("payload").and_then(|p| p.get("dataCrc32c")) {
            if sum.as_str().and_then(|s| s.parse::<u32>().ok()) != Some(crc32c(&decoded)) {
                return Err(Error::Checksum);
            }
        }
        SecretValue::new(decoded)
    }
}

/// The CRC32C (Castagnoli) of `data`. It finds damage, not an attacker: against those there is TLS.
fn crc32c(data: &[u8]) -> u32 {
    !data.iter().fold(!0, |crc, byte| {
        (0..8).fold(crc ^ u32::from(*byte), |c, _| (c >> 1) ^ (0x82f6_3b78 & 0u32.wrapping_sub(c & 1)))
    })
}
