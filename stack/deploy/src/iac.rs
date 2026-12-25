// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! Infrastructure as code (OpenTofu / Terraform HCL) templates for the four
//! cloud providers, written from one `App` description.
//!
//! Owns: HCL generators for Google Cloud, AWS, Azure and Oracle Cloud.
//! Each cloud uses its own region names (e.g. `us-central1` for Google Cloud,
//! `us-east-1` for AWS, `eastus` for Azure, `us-ashburn-1` for OCI), so set
//! `app.region(...)` for the target provider before generating its file.

use crate::ecs::fargate_size;
use crate::{App, DeployError};

/// Maximum memory of Azure Container Apps consumption plan in 512 MiB steps
/// (16 steps = 4.00 vCPU / 8.0 GiB), matching `container_apps.rs`.
const AZURE_MAX_STEPS: u32 = 16;
const AZURE_MAX_REPLICAS: u32 = 1000;

/// Google Cloud OpenTofu/Terraform HCL: the two APIs, an Artifact Registry
/// repository called like the app, and a Cloud Run v2 service with scaling
/// limits, port and health probe, whose address is the output `url`. The image
/// has to be there before the service: apply the repository first
/// (`-target`), push, then apply the rest. The service can be called only with
/// an account of the project.
pub fn gcp_hcl(app: &App) -> String {
    format!(
        "terraform {{\n\
         \x20 required_version = \">= 1.6\"\n\
         \x20 required_providers {{\n\
         \x20   google = {{\n\
         \x20     source  = \"hashicorp/google\"\n\
         \x20     version = \"~> 6.0\"\n\
         \x20   }}\n\
         \x20 }}\n\
         }}\n\n\
         variable \"project_id\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         variable \"region\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         provider \"google\" {{\n\
         \x20 project = var.project_id\n\
         \x20 region  = var.region\n\
         }}\n\n\
         resource \"google_project_service\" \"needed\" {{\n\
         \x20 for_each           = toset([\"artifactregistry.googleapis.com\", \"run.googleapis.com\"])\n\
         \x20 service            = each.value\n\
         \x20 disable_on_destroy = false\n\
         }}\n\n\
         resource \"google_artifact_registry_repository\" \"{name}\" {{\n\
         \x20 location      = var.region\n\
         \x20 repository_id = \"{name}\"\n\
         \x20 format        = \"DOCKER\"\n\
         \x20 depends_on    = [google_project_service.needed]\n\
         }}\n\n\
         resource \"google_cloud_run_v2_service\" \"{name}\" {{\n\
         \x20 name     = \"{name}\"\n\
         \x20 location = var.region\n\
         \x20 # Without this the provider refuses `destroy`. The service holds no data.\n\
         \x20 deletion_protection = false\n\
         \x20 depends_on          = [google_project_service.needed]\n\n\
         \x20 template {{\n\
         \x20   scaling {{\n\
         \x20     min_instance_count = {min}\n\
         \x20     max_instance_count = {max}\n\
         \x20   }}\n\
         \x20   containers {{\n\
         \x20     image = \"{image}\"\n\
         \x20     ports {{\n\
         \x20       container_port = {port}\n\
         \x20     }}\n\
         \x20     resources {{\n\
         \x20       limits = {{\n\
         \x20         memory = \"{mem}Mi\"\n\
         \x20         cpu    = \"1\"\n\
         \x20       }}\n\
         \x20       # CPU during requests only. With `resources` the provider's default is\n\
         \x20       # always, which Cloud Run refuses below 512 MiB.\n\
         \x20       cpu_idle = true\n\
         \x20     }}\n\
         \x20     liveness_probe {{\n\
         \x20       http_get {{\n\
         \x20         path = \"{health}\"\n\
         \x20       }}\n\
         \x20     }}\n\
         \x20   }}\n\
         \x20 }}\n\
         }}\n\n\
         output \"url\" {{\n\
         \x20 value = google_cloud_run_v2_service.{name}.uri\n\
         }}\n",
        name = app.name,
        min = app.min,
        max = app.max,
        image = app.image,
        port = app.port,
        mem = app.memory_mb,
        health = app.health,
    )
}

/// AWS OpenTofu/Terraform HCL: ECR repository, ECS cluster, Fargate task
/// definition (with valid `fargate_size` CPU/memory pair and
/// `execution_role_arn` for ECR pulls) and `aws_ecs_service` with VPC
/// networking.
pub fn aws_hcl(app: &App) -> Result<String, DeployError> {
    let (cpu, mem) = fargate_size(app.memory_mb)?;
    let desired = app.min.max(1);
    let (volume, mount) = match &app.data {
        Some(dir) => (
            "\n\x20 volume {\n\x20   name = \"data\"\n\x20 }",
            format!("\n\x20   mountPoints            = [{{ sourceVolume = \"data\", containerPath = \"{dir}\" }}]"),
        ),
        None => ("", String::new()),
    };
    Ok(format!(
        "terraform {{\n\
         \x20 required_version = \">= 1.6\"\n\
         \x20 required_providers {{\n\
         \x20   aws = {{\n\
         \x20     source  = \"hashicorp/aws\"\n\
         \x20     version = \"~> 5.0\"\n\
         \x20   }}\n\
         \x20 }}\n\
         }}\n\n\
         variable \"region\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         variable \"execution_role_arn\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         variable \"subnet_ids\" {{\n\
         \x20 type = list(string)\n\
         }}\n\n\
         variable \"security_group_ids\" {{\n\
         \x20 type = list(string)\n\
         }}\n\n\
         provider \"aws\" {{\n\
         \x20 region = var.region\n\
         }}\n\n\
         resource \"aws_ecr_repository\" \"{name}\" {{\n\
         \x20 name                 = \"{name}\"\n\
         \x20 image_tag_mutability = \"IMMUTABLE\"\n\
         }}\n\n\
         resource \"aws_ecs_cluster\" \"{name}\" {{\n\
         \x20 name = \"{name}\"\n\
         }}\n\n\
         resource \"aws_ecs_task_definition\" \"{name}\" {{\n\
         \x20 family                   = \"{name}\"\n\
         \x20 execution_role_arn       = var.execution_role_arn\n\
         \x20 network_mode             = \"awsvpc\"\n\
         \x20 requires_compatibilities = [\"FARGATE\"]\n\
         \x20 cpu                      = \"{cpu}\"\n\
         \x20 memory                   = \"{mem}\"{volume}\n\
         \x20 container_definitions = jsonencode([{{\n\
         \x20   name                   = \"{name}\"\n\
         \x20   image                  = \"{image}\"\n\
         \x20   essential              = true\n\
         \x20   user                   = \"65534:65534\"\n\
         \x20   readonlyRootFilesystem = true\n\
         \x20   portMappings           = [{{ containerPort = {port}, protocol = \"tcp\" }}]\n\
         \x20   environment            = [{{ name = \"PORT\", value = \"{port}\" }}]{mount}\n\
         \x20 }}])\n\
         }}\n\n\
         resource \"aws_ecs_service\" \"{name}\" {{\n\
         \x20 name            = \"{name}\"\n\
         \x20 cluster         = aws_ecs_cluster.{name}.id\n\
         \x20 task_definition = aws_ecs_task_definition.{name}.arn\n\
         \x20 desired_count   = {desired}\n\
         \x20 launch_type     = \"FARGATE\"\n\n\
         \x20 network_configuration {{\n\
         \x20   subnets          = var.subnet_ids\n\
         \x20   security_groups  = var.security_group_ids\n\
         \x20   assign_public_ip = true\n\
         \x20 }}\n\
         }}\n",
        name = app.name,
        cpu = cpu,
        mem = mem,
        image = app.image,
        port = app.port,
        desired = desired,
    ))
}

/// Azure OpenTofu/Terraform HCL: resource group, Container Apps environment
/// and Container App using valid Consumption plan `(cpu, memory)` pairs.
pub fn azure_hcl(app: &App) -> Result<String, DeployError> {
    let steps = app.memory_mb.div_ceil(512);
    if steps > AZURE_MAX_STEPS {
        return Err(DeployError::BadNumber("memory"));
    }
    if app.max > AZURE_MAX_REPLICAS {
        return Err(DeployError::BadNumber("instances"));
    }
    Ok(format!(
        "terraform {{\n\
         \x20 required_version = \">= 1.6\"\n\
         \x20 required_providers {{\n\
         \x20   azurerm = {{\n\
         \x20     source  = \"hashicorp/azurerm\"\n\
         \x20     version = \"~> 4.0\"\n\
         \x20   }}\n\
         \x20 }}\n\
         }}\n\n\
         variable \"region\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         provider \"azurerm\" {{\n\
         \x20 features {{}}\n\
         }}\n\n\
         resource \"azurerm_resource_group\" \"{name}\" {{\n\
         \x20 name     = \"{name}-rg\"\n\
         \x20 location = var.region\n\
         }}\n\n\
         resource \"azurerm_container_app_environment\" \"{name}\" {{\n\
         \x20 name                = \"{name}-env\"\n\
         \x20 location            = azurerm_resource_group.{name}.location\n\
         \x20 resource_group_name = azurerm_resource_group.{name}.name\n\
         }}\n\n\
         resource \"azurerm_container_app\" \"{name}\" {{\n\
         \x20 name                         = \"{name}\"\n\
         \x20 container_app_environment_id = azurerm_container_app_environment.{name}.id\n\
         \x20 resource_group_name          = azurerm_resource_group.{name}.name\n\
         \x20 revision_mode                = \"Single\"\n\n\
         \x20 template {{\n\
         \x20   min_replicas = {min}\n\
         \x20   max_replicas = {max}\n\
         \x20   container {{\n\
         \x20     name   = \"{name}\"\n\
         \x20     image  = \"{image}\"\n\
         \x20     cpu    = {cpu}.{hundredths:02}\n\
         \x20     memory = \"{gib}.{tenths}Gi\"\n\
         \x20     env {{\n\
         \x20       name  = \"PORT\"\n\
         \x20       value = \"{port}\"\n\
         \x20     }}\n\
         \x20     liveness_probe {{\n\
         \x20       transport = \"HTTP\"\n\
         \x20       port      = {port}\n\
         \x20       path      = \"{health}\"\n\
         \x20     }}\n\
         \x20   }}\n\
         \x20 }}\n\n\
         \x20 ingress {{\n\
         \x20   external_enabled = true\n\
         \x20   target_port      = {port}\n\
         \x20   traffic_weight {{\n\
         \x20     latest_revision = true\n\
         \x20     percentage      = 100\n\
         \x20   }}\n\
         \x20 }}\n\
         }}\n",
        name = app.name,
        min = app.min,
        max = app.max,
        image = app.image,
        cpu = steps / 4,
        hundredths = steps % 4 * 25,
        gib = steps / 2,
        tenths = steps % 2 * 5,
        port = app.port,
        health = app.health,
    ))
}

/// Oracle Cloud OpenTofu/Terraform HCL: OCI Container Instance resource with
/// required `vnics` (`subnet_id`), non-root user 65534, read-only root
/// filesystem and HTTP health check.
pub fn oci_hcl(app: &App) -> String {
    let (ocpus, gb) = crate::oci_container::flex_size(app.memory_mb);
    format!(
        "terraform {{\n\
         \x20 required_version = \">= 1.6\"\n\
         \x20 required_providers {{\n\
         \x20   oci = {{\n\
         \x20     source  = \"oracle/oci\"\n\
         \x20     version = \"~> 6.0\"\n\
         \x20   }}\n\
         \x20 }}\n\
         }}\n\n\
         variable \"compartment_id\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         variable \"availability_domain\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         variable \"subnet_id\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         variable \"region\" {{\n\
         \x20 type = string\n\
         }}\n\n\
         provider \"oci\" {{\n\
         \x20 region = var.region\n\
         }}\n\n\
         resource \"oci_container_instances_container_instance\" \"{name}\" {{\n\
         \x20 compartment_id      = var.compartment_id\n\
         \x20 availability_domain = var.availability_domain\n\
         \x20 display_name        = \"{name}\"\n\
         \x20 shape               = \"CI.Standard.E4.Flex\"\n\n\
         \x20 shape_config {{\n\
         \x20   ocpus         = {ocpus}\n\
         \x20   memory_in_gbs = {gb}\n\
         \x20 }}\n\n\
         \x20 vnics {{\n\
         \x20   subnet_id = var.subnet_id\n\
         \x20 }}\n\n\
         \x20 containers {{\n\
         \x20   display_name = \"{name}\"\n\
         \x20   image_url    = \"{image}\"\n\
         \x20   environment_variables = {{\n\
         \x20     PORT = \"{port}\"\n\
         \x20   }}\n\
         \x20   security_context {{\n\
         \x20     security_context_type          = \"LINUX\"\n\
         \x20     run_as_user                    = 65534\n\
         \x20     run_as_group                   = 65534\n\
         \x20     is_non_root_user_check_enabled = true\n\
         \x20     is_root_file_system_readonly   = true\n\
         \x20   }}\n\
         \x20   health_checks {{\n\
         \x20     health_check_type = \"HTTP\"\n\
         \x20     port              = {port}\n\
         \x20     path              = \"{health}\"\n\
         \x20   }}\n\
         \x20 }}\n\
         }}\n",
        name = app.name,
        ocpus = ocpus,
        gb = gb,
        image = app.image,
        port = app.port,
        health = app.health,
    )
}
