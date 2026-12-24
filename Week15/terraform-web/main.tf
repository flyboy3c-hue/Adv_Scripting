terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = var.region
}

# Availability zones in the selected region
data "aws_availability_zones" "available" {
  state = "available"
}

# Networking: VPC with public and private subnets, no NAT/VPN gateway
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 6.0"

  name = "week15-vpc"
  cidr = "10.0.0.0/16"

  azs             = data.aws_availability_zones.available.names
  public_subnets  = var.public_subnets
  private_subnets = var.private_subnets

  map_public_ip_on_launch = true
  enable_nat_gateway      = false
  enable_vpn_gateway      = false
}

# Security group for the web servers: HTTP (80) from anywhere
module "web_sg" {
  source  = "terraform-aws-modules/security-group/aws//modules/http-80"
  version = "~> 5.0"

  name                = "web-sg"
  use_name_prefix     = false
  description         = "Allow HTTP from anywhere"
  vpc_id              = module.vpc.vpc_id
  ingress_cidr_blocks = ["0.0.0.0/0"]
}

# Latest Amazon Linux 2 AMI
data "aws_ami" "amazon_linux" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["amzn2-ami-hvm-*-x86_64-gp2"]
  }
}

# Web server
module "web_server" {
  source  = "terraform-aws-modules/ec2-instance/aws"
  version = "~> 6.0"

  name          = "jeff-web-server"
  ami           = data.aws_ami.amazon_linux.id
  instance_type = "t2.micro"
  key_name      = "vockey"
  subnet_id     = module.vpc.public_subnets[0]

  # Use web-sg only (newer module versions otherwise create their own group)
  create_security_group  = false
  vpc_security_group_ids = [module.web_sg.security_group_id]

  user_data = templatefile("${path.module}/init-script.sh", {
    file_content = "Jeff Hildebrand"
  })
}

output "web_server_public_ip" {
  description = "Public IP address of the web server"
  value       = module.web_server.public_ip
}
