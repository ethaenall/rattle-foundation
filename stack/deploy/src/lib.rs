// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! `deploy`: deploy files for common container hosts, written from one
//! description of the app.
//!
//! Owns: `App`, its checks (`app`), the container writers (`fly`,
//! `cloud_run`, `container_apps`, `ecs`, `kubernetes`, `oci_container`),
//! and container registry URIs and configs (`registry`) for Google Cloud,
//! AWS, Azure and Oracle Cloud. Never absorbs: building or
//! pushing the image (`cloud/Containerfile`), calling a host's API, or
//! secrets (the host keeps them; a file here never holds one).
//!
//! The properties it keeps, tested in `tests.rs`: each file names the
//! app's image, port and health path, and runs it as a non-root user on a
//! read-only root where the host allows it; a name, image or path that
//! could break out of its place in the file is refused before anything is
//! written, and every one that is let through is written as a quoted
//! string, so YAML never reads `true`, `null` or `12345` as anything else;
//! the same app always gives the same bytes.

pub mod actions;
mod app;
pub mod cloud_run;
pub mod container_apps;
pub mod ecs;
pub mod eventbridge;
pub mod fly;
pub mod iac;
pub mod kubernetes;
pub mod oci_container;
pub mod registry;
pub mod schedule;
pub mod static_site;

pub use actions::CiDeploy;
pub use app::{App, DeployError};
pub use registry::{Registry, RegistryError};
pub use eventbridge::EventBridgeSchedule;
pub use schedule::{Schedule, ScheduleError};

#[cfg(test)]
mod tests;
#[cfg(test)]
mod workflow_tests;
