// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! GitHub Actions OIDC deploy workflows for Google Cloud, AWS and Azure.
//!
//! Owns: `CiDeploy` and the three deterministic workflow YAML writers. Each
//! workflow uses OpenID Connect (`id-token: write`) with short-lived
//! credentials, pins every third-party action to a full 40-character commit
//! SHA, sets `permissions: contents: read`, guards concurrent deploys with a
//! `concurrency` group, caps runs at `timeout-minutes: 15`, and never embeds
//! or references static secrets. A run that somebody starts by hand deploys
//! the named branch only, as a push does, and the image is built before the
//! job logs in to the cloud (see `checkout_and_build`).

use crate::{App, DeployError};

const ACTION_CHECKOUT: &str =
    "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1";
const ACTION_GCP_AUTH: &str =
    "google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77 # v3.1.0";
const ACTION_GCP_SETUP_GCLOUD: &str =
    "google-github-actions/setup-gcloud@aa5489c8933f4cc7a4f7d45035b3b1440c9c10db # v3.0.1";
const ACTION_AWS_CREDENTIALS: &str =
    "aws-actions/configure-aws-credentials@789683517d297d8e6dae7a179e3ab5483a61a739 # v6.3.3";
const ACTION_AWS_ECR_LOGIN: &str =
    "aws-actions/amazon-ecr-login@4e2d8e39d7a39068ab482ed3757ebcfbe06f5e47 # v2.2.1";
const ACTION_AZURE_LOGIN: &str =
    "azure/login@dd104cccd42cbd608de2c6d3d0c5822097a29b4e # v3.1.1";

/// Configuration for generating a GitHub Actions OIDC deploy workflow.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CiDeploy {
    pub(crate) app: App,
    pub(crate) registry_host: String,
    pub(crate) role_or_provider: String,
    pub(crate) environment: String,
    pub(crate) branch: String,
    pub(crate) target: Option<String>,
}

fn is_safe_registry(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 253
        && !s.starts_with('/')
        && !s.ends_with('/')
        && !s.contains("..")
        && s.chars().all(|c| c.is_ascii_alphanumeric() || "._-/".contains(c))
}

fn is_safe_identity(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 512
        && s.chars().all(|c| c.is_ascii_alphanumeric() || "._-/:@=".contains(c))
}

fn is_safe_env(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 63
        && s.chars().all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
}

fn is_safe_branch(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 128
        && !s.starts_with('/')
        && !s.ends_with('/')
        && !s.contains("..")
        && s.chars().all(|c| c.is_ascii_alphanumeric() || "._-/".contains(c))
}

fn is_safe_target(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 256
        && s.chars().all(|c| c.is_ascii_alphanumeric() || "._-/:@".contains(c))
}

impl CiDeploy {
    /// Creates a CI deploy description for `app`, pushing to `registry_host`
    /// and authenticating via `role_or_provider` (GCP Workload Identity
    /// Provider, AWS IAM Role ARN, or Azure Client ID).
    ///
    /// Defaults to the `"production"` GitHub Actions environment and the
    /// `"main"` branch.
    ///
    /// The workflows of Google Cloud and AWS deploy to the region of `app`. An
    /// [`App`] starts in `iad`, a region that only Fly.io has, so give it one of
    /// the cloud's own with [`App::region`] first, such as `us-central1` or
    /// `us-east-1`.
    pub fn new(
        app: App,
        registry_host: &str,
        role_or_provider: &str,
    ) -> Result<CiDeploy, DeployError> {
        if !is_safe_registry(registry_host) {
            return Err(DeployError::BadField("registry_host", registry_host.to_string()));
        }
        if !is_safe_identity(role_or_provider) {
            return Err(DeployError::BadField("role_or_provider", role_or_provider.to_string()));
        }
        Ok(CiDeploy {
            app,
            registry_host: registry_host.to_string(),
            role_or_provider: role_or_provider.to_string(),
            environment: "production".to_string(),
            branch: "main".to_string(),
            target: None,
        })
    }

    /// Sets the GitHub Actions deployment environment (e.g. `"production"` or
    /// `"staging"`).
    pub fn environment(mut self, environment: &str) -> Result<CiDeploy, DeployError> {
        if !is_safe_env(environment) {
            return Err(DeployError::BadField("environment", environment.to_string()));
        }
        self.environment = environment.to_string();
        Ok(self)
    }

    /// Sets the git branch that triggers deployments (default: `"main"`).
    pub fn branch(mut self, branch: &str) -> Result<CiDeploy, DeployError> {
        if !is_safe_branch(branch) {
            return Err(DeployError::BadField("branch", branch.to_string()));
        }
        self.branch = branch.to_string();
        Ok(self)
    }

    /// Sets an optional cloud-specific target identifier:
    /// - Google Cloud: service account email for Workload Identity Federation
    /// - AWS: ECS cluster name (defaults to the app name)
    /// - Azure: resource group name (defaults to the app name)
    pub fn target(mut self, target: &str) -> Result<CiDeploy, DeployError> {
        if !is_safe_target(target) {
            return Err(DeployError::BadField("target", target.to_string()));
        }
        self.target = Some(target.to_string());
        Ok(self)
    }

    /// Returns the underlying [`App`].
    pub fn app(&self) -> &App {
        &self.app
    }
}

/// The first steps of each workflow: the code, and the image made of it.
///
/// The image is built before the job has any credential of the cloud, and the
/// token of the checkout is not left in `.git`. `docker build .` sends the
/// whole folder to the build, where a `COPY . .` puts it into the image, and
/// `google-github-actions/auth` writes its credentials file into that folder.
fn checkout_and_build() -> String {
    format!(
        "    steps:\n\
         \x20     - name: \"Checkout\"\n\
         \x20       uses: {ACTION_CHECKOUT}\n\
         \x20       with:\n\
         \x20         persist-credentials: false\n\
         \x20     - name: \"Build the image\"\n\
         \x20       run: |\n\
         \x20         docker build -t \"$IMAGE_REF\" .\n"
    )
}

fn workflow_header(cloud_label: &str, cloud_slug: &str, cfg: &CiDeploy) -> String {
    format!(
        "name: \"Deploy {name} ({cloud_label})\"\n\
         on:\n\
         \x20 push:\n\
         \x20   branches:\n\
         \x20     - \"{branch}\"\n\
         \x20 workflow_dispatch:\n\
         permissions:\n\
         \x20 contents: read\n\
         \x20 id-token: write\n\
         concurrency:\n\
         \x20 group: \"deploy-{cloud_slug}-{name}-{env}\"\n\
         \x20 cancel-in-progress: false\n\
         jobs:\n\
         \x20 deploy:\n\
         \x20   if: \"github.ref == 'refs/heads/{branch}'\"\n\
         \x20   runs-on: ubuntu-latest\n\
         \x20   environment: \"{env}\"\n\
         \x20   timeout-minutes: 15\n\
         \x20   env:\n\
         \x20     APP_NAME: \"{name}\"\n\
         \x20     APP_REGION: \"{region}\"\n\
         \x20     APP_PORT: \"{port}\"\n\
         \x20     APP_MEMORY_MB: \"{mem}\"\n\
         \x20     APP_MIN_INSTANCES: \"{min}\"\n\
         \x20     APP_MAX_INSTANCES: \"{max}\"\n\
         \x20     REGISTRY_HOST: \"{registry}\"\n\
         \x20     IMAGE_REF: \"{registry}/{name}:${{{{ github.sha }}}}\"\n",
        name = cfg.app.name,
        cloud_label = cloud_label,
        cloud_slug = cloud_slug,
        branch = cfg.branch,
        env = cfg.environment,
        region = cfg.app.region,
        port = cfg.app.port,
        mem = cfg.app.memory_mb,
        min = cfg.app.min,
        max = cfg.app.max,
        registry = cfg.registry_host,
    )
}

/// Generates a GitHub Actions workflow for Google Cloud: Workload Identity
/// Federation (`google-github-actions/auth`), Artifact Registry push, and
/// Cloud Run deploy.
pub fn gcp_workflow_yaml(cfg: &CiDeploy) -> String {
    let mut out = workflow_header("Google Cloud", "gcp", cfg);
    let sa_line = match &cfg.target {
        Some(sa) => format!("          service_account: \"{sa}\"\n"),
        None => String::new(),
    };
    out.push_str(&checkout_and_build());
    out.push_str(&format!(
        "      - name: \"Authenticate to Google Cloud\"\n\
         \x20       uses: {gcp_auth}\n\
         \x20       with:\n\
         \x20         workload_identity_provider: \"{provider}\"\n\
         {sa_line}\
         \x20     - name: \"Set up Cloud SDK\"\n\
         \x20       uses: {setup_gcloud}\n\
         \x20     - name: \"Push to Artifact Registry\"\n\
         \x20       run: |\n\
         \x20         gcloud auth configure-docker \"${{REGISTRY_HOST%%/*}}\" --quiet\n\
         \x20         docker push \"$IMAGE_REF\"\n\
         \x20     - name: \"Deploy to Cloud Run\"\n\
         \x20       run: |\n\
         \x20         gcloud run deploy \"$APP_NAME\" \\\n\
         \x20           --image \"$IMAGE_REF\" \\\n\
         \x20           --region \"$APP_REGION\" \\\n\
         \x20           --port \"$APP_PORT\" \\\n\
         \x20           --memory \"${{APP_MEMORY_MB}}Mi\" \\\n\
         \x20           --min-instances \"$APP_MIN_INSTANCES\" \\\n\
         \x20           --max-instances \"$APP_MAX_INSTANCES\" \\\n\
         \x20           --quiet\n",
        gcp_auth = ACTION_GCP_AUTH,
        setup_gcloud = ACTION_GCP_SETUP_GCLOUD,
        provider = cfg.role_or_provider,
        sa_line = sa_line,
    ));
    out
}

/// Generates a GitHub Actions workflow for AWS: OIDC role assumption
/// (`aws-actions/configure-aws-credentials`), ECR push, task definition
/// revision registration with the new image tag, and ECS service update.
pub fn aws_workflow_yaml(cfg: &CiDeploy) -> String {
    let mut out = workflow_header("AWS", "aws", cfg);
    let cluster = cfg.target.as_deref().unwrap_or(&cfg.app.name);
    out.push_str(&format!("      ECS_CLUSTER: \"{cluster}\"\n"));
    out.push_str(&checkout_and_build());
    out.push_str(&format!(
        "      - name: \"Configure AWS credentials\"\n\
         \x20       uses: {aws_creds}\n\
         \x20       with:\n\
         \x20         role-to-assume: \"{role}\"\n\
         \x20         aws-region: \"{region}\"\n\
         \x20     - name: \"Log in to Amazon ECR\"\n\
         \x20       uses: {ecr_login}\n\
         \x20     - name: \"Push to ECR\"\n\
         \x20       run: |\n\
         \x20         docker push \"$IMAGE_REF\"\n\
         \x20     - name: \"Deploy to Amazon ECS\"\n\
         \x20       run: |\n\
         \x20         CURRENT_TASK_DEF=\"$(aws ecs describe-services \\\n\
         \x20           --cluster \"$ECS_CLUSTER\" \\\n\
         \x20           --services \"$APP_NAME\" \\\n\
         \x20           --region \"$APP_REGION\" \\\n\
         \x20           --query 'services[0].taskDefinition' \\\n\
         \x20           --output text)\"\n\
         \x20         NEW_TASK_DEF_JSON=\"$(aws ecs describe-task-definition \\\n\
         \x20           --task-definition \"$CURRENT_TASK_DEF\" \\\n\
         \x20           --region \"$APP_REGION\" \\\n\
         \x20           --query 'taskDefinition' | jq --arg img \"$IMAGE_REF\" --arg name \"$APP_NAME\" '\n\
         \x20             del(.taskDefinitionArn, .revision, .status, .requiresAttributes, .compatibilities, .registeredAt, .registeredBy, .deregisteredAt)\n\
         \x20             | .containerDefinitions |= map(if .name == $name then .image = $img else . end)\n\
         \x20           ')\"\n\
         \x20         NEW_TASK_DEF=\"$(aws ecs register-task-definition \\\n\
         \x20           --region \"$APP_REGION\" \\\n\
         \x20           --cli-input-json \"$NEW_TASK_DEF_JSON\" \\\n\
         \x20           --query 'taskDefinition.taskDefinitionArn' \\\n\
         \x20           --output text)\"\n\
         \x20         aws ecs update-service \\\n\
         \x20           --cluster \"$ECS_CLUSTER\" \\\n\
         \x20           --service \"$APP_NAME\" \\\n\
         \x20           --task-definition \"$NEW_TASK_DEF\" \\\n\
         \x20           --region \"$APP_REGION\"\n",
        aws_creds = ACTION_AWS_CREDENTIALS,
        ecr_login = ACTION_AWS_ECR_LOGIN,
        role = cfg.role_or_provider,
        region = cfg.app.region,
    ));
    out
}

/// Generates a GitHub Actions workflow for Azure: OIDC federated login
/// (`azure/login`), ACR push, and Container Apps deploy.
pub fn azure_workflow_yaml(cfg: &CiDeploy) -> String {
    let mut out = workflow_header("Azure", "azure", cfg);
    let resource_group = cfg.target.as_deref().unwrap_or(&cfg.app.name);
    out.push_str(&format!("      AZURE_RESOURCE_GROUP: \"{resource_group}\"\n"));
    out.push_str(&checkout_and_build());
    out.push_str(&format!(
        "      - name: \"Log in to Azure via OIDC\"\n\
         \x20       uses: {azure_login}\n\
         \x20       with:\n\
         \x20         client-id: \"{client_id}\"\n\
         \x20         tenant-id: \"${{{{ vars.AZURE_TENANT_ID }}}}\"\n\
         \x20         subscription-id: \"${{{{ vars.AZURE_SUBSCRIPTION_ID }}}}\"\n\
         \x20     - name: \"Push to ACR\"\n\
         \x20       run: |\n\
         \x20         az acr login --name \"${{REGISTRY_HOST%%.*}}\"\n\
         \x20         docker push \"$IMAGE_REF\"\n\
         \x20     - name: \"Deploy to Azure Container Apps\"\n\
         \x20       run: |\n\
         \x20         az containerapp update \\\n\
         \x20           --name \"$APP_NAME\" \\\n\
         \x20           --resource-group \"$AZURE_RESOURCE_GROUP\" \\\n\
         \x20           --image \"$IMAGE_REF\"\n",
        azure_login = ACTION_AZURE_LOGIN,
        client_id = cfg.role_or_provider,
    ));
    out
}
