terraform {
  required_version = ">= 1.11.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      turma   = "eda262"
      grupo   = "g04"
      projeto = "engenharia-de-dados"
    }
  }
}
