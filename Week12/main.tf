terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }

  required_version = ">= 0.14.9"
}

provider "aws" {
  profile = "default"
  region  = "us-east-1"
}

data "aws_iam_role" "lab_role" {
  name = "LabRole"
}

resource "aws_lambda_function" "Jeff_lambda" {
  filename      = "stopEC2.zip"
  function_name = "jeff_stopEC2"
  role          = data.aws_iam_role.lab_role.arn
  runtime       = "python3.9"
  handler       = "stopEC2.lambda_handler"
}
