"""
Week 15 - Step 1: Security group monitor.

Finds every EC2 instance, collects every security group attached to each
instance, and checks each group for SSH (port 22) open to the whole
internet (0.0.0.0/0 or ::/0). Any such rule is removed with
revoke_security_group_ingress(). Rules that allow port 22 from a
specific IP/CIDR are left alone.

Usage:
    python monitor_security.py               # scan and fix
    python monitor_security.py --dry-run     # scan only, change nothing
    python monitor_security.py --region us-west-2
"""

import argparse

import boto3
from botocore.exceptions import ClientError

SSH_PORT = 22
OPEN_IPV4 = "0.0.0.0/0"
OPEN_IPV6 = "::/0"
DEFAULT_REGION = "us-east-1"


def get_instance_security_groups(ec2):
    """Return {group_id: [instance descriptions]} for every EC2 instance."""
    groups = {}
    paginator = ec2.get_paginator("describe_instances")

    print("=" * 70)
    print("Scanning EC2 instances...")
    print("=" * 70)

    for page in paginator.paginate():
        for reservation in page["Reservations"]:
            for instance in reservation["Instances"]:
                instance_id = instance["InstanceId"]
                state = instance["State"]["Name"]
                name = next(
                    (t["Value"] for t in instance.get("Tags", []) if t["Key"] == "Name"),
                    "(no name)",
                )
                label = f"{instance_id} ({name})"

                # Groups on the instance plus any on extra network interfaces.
                attached = {sg["GroupId"]: sg["GroupName"] for sg in instance.get("SecurityGroups", [])}
                for eni in instance.get("NetworkInterfaces", []):
                    for sg in eni.get("Groups", []):
                        attached[sg["GroupId"]] = sg["GroupName"]

                print(f"\nInstance {label} - state: {state}")
                if not attached:
                    print("  No security groups attached.")
                for group_id, group_name in attached.items():
                    print(f"  Security group: {group_name} ({group_id})")
                    groups.setdefault(group_id, []).append(label)

    return groups


def rule_covers_ssh(permission):
    """True if this ingress permission includes TCP port 22."""
    protocol = permission["IpProtocol"]
    if protocol == "-1":  # "All traffic"
        return True
    if protocol not in ("tcp", "6"):
        return False
    return permission.get("FromPort", 0) <= SSH_PORT <= permission.get("ToPort", 65535)


def describe_port_range(permission):
    if permission["IpProtocol"] == "-1":
        return "all traffic"
    from_port, to_port = permission.get("FromPort"), permission.get("ToPort")
    ports = str(from_port) if from_port == to_port else f"{from_port}-{to_port}"
    return f"{permission['IpProtocol']} port {ports}"


def print_rules(group):
    print("  Inbound rules:")
    if not group["IpPermissions"]:
        print("    (none)")
    for perm in group["IpPermissions"]:
        sources = [r["CidrIp"] for r in perm.get("IpRanges", [])]
        sources += [r["CidrIpv6"] for r in perm.get("Ipv6Ranges", [])]
        sources += [p["GroupId"] for p in perm.get("UserIdGroupPairs", [])]
        sources += [p["PrefixListId"] for p in perm.get("PrefixListIds", [])]
        print(f"    {describe_port_range(perm):<22} from {', '.join(sources) or '(none)'}")


def check_and_fix_group(ec2, group, instances, dry_run):
    """Check one security group; revoke internet-open SSH rules. Returns count revoked."""
    group_id, group_name = group["GroupId"], group["GroupName"]

    print("\n" + "-" * 70)
    print(f"Security group: {group_name} ({group_id})")
    print(f"  Used by: {', '.join(instances)}")
    print_rules(group)

    revoked = 0
    ssh_open = False

    for perm in group["IpPermissions"]:
        if not rule_covers_ssh(perm):
            continue

        open_v4 = [r for r in perm.get("IpRanges", []) if r["CidrIp"] == OPEN_IPV4]
        open_v6 = [r for r in perm.get("Ipv6Ranges", []) if r["CidrIpv6"] == OPEN_IPV6]

        restricted = [r["CidrIp"] for r in perm.get("IpRanges", []) if r["CidrIp"] != OPEN_IPV4]
        restricted += [r["CidrIpv6"] for r in perm.get("Ipv6Ranges", []) if r["CidrIpv6"] != OPEN_IPV6]
        if restricted:
            print(f"  OK: port 22 ({describe_port_range(perm)}) is allowed only from "
                  f"specific addresses: {', '.join(restricted)}")

        if not open_v4 and not open_v6:
            continue

        ssh_open = True
        open_cidrs = [r["CidrIp"] for r in open_v4] + [r["CidrIpv6"] for r in open_v6]
        print(f"  ALERT: port 22 is OPEN TO THE INTERNET via rule "
              f"'{describe_port_range(perm)}' from {', '.join(open_cidrs)}")
        if perm["IpProtocol"] == "-1" or perm.get("FromPort") != perm.get("ToPort"):
            print("  NOTE: this rule covers more than port 22, so the whole rule "
                  "for the open source will be removed.")

        # Revoke only the internet-open sources of this rule, keeping the rest.
        to_revoke = {"IpProtocol": perm["IpProtocol"]}
        if "FromPort" in perm:
            to_revoke["FromPort"] = perm["FromPort"]
            to_revoke["ToPort"] = perm["ToPort"]
        if open_v4:
            to_revoke["IpRanges"] = [{"CidrIp": OPEN_IPV4}]
        if open_v6:
            to_revoke["Ipv6Ranges"] = [{"CidrIpv6": OPEN_IPV6}]

        if dry_run:
            print("  DRY RUN: would revoke this rule (no changes made).")
            continue

        try:
            response = ec2.revoke_security_group_ingress(GroupId=group_id, IpPermissions=[to_revoke])
            if response.get("Return"):
                revoked += 1
                print(f"  SUCCESS: removed internet access to port 22 from {group_name} ({group_id}).")
            else:
                print(f"  WARNING: AWS did not confirm the revoke for {group_name}: {response}")
        except ClientError as err:
            print(f"  ERROR: could not revoke rule on {group_name}: {err}")

    if not ssh_open:
        print("  OK: port 22 is NOT open to the internet.")

    return revoked


def run(region, dry_run=False):
    ec2 = boto3.client("ec2", region_name=region)
    print(f"Region: {region}{'  (DRY RUN - no changes will be made)' if dry_run else ''}")

    groups = get_instance_security_groups(ec2)
    if not groups:
        print("\nNo EC2 instances with security groups found. Nothing to check.")
        return {"groups_checked": 0, "rules_revoked": 0}

    print("\n" + "=" * 70)
    print(f"Checking {len(groups)} security group(s) for SSH (port 22) open to the internet...")
    print("=" * 70)

    revoked = 0
    response = ec2.describe_security_groups(GroupIds=list(groups))
    for group in response["SecurityGroups"]:
        revoked += check_and_fix_group(ec2, group, groups[group["GroupId"]], dry_run)

    print("\n" + "=" * 70)
    print(f"Done. Security groups checked: {len(groups)}. Rules revoked: {revoked}.")
    print("=" * 70)
    return {"groups_checked": len(groups), "rules_revoked": revoked}


def lambda_handler(event, context):
    """Entry point if this script is deployed to AWS Lambda (e.g. on a schedule)."""
    import os

    region = (event or {}).get("region") or os.environ.get("AWS_REGION", DEFAULT_REGION)
    return run(region, dry_run=bool((event or {}).get("dry_run", False)))


def main():
    parser = argparse.ArgumentParser(description="Close SSH (port 22) open to the internet on EC2 security groups.")
    parser.add_argument("--region", default=boto3.session.Session().region_name or DEFAULT_REGION)
    parser.add_argument("--dry-run", action="store_true", help="report only, do not revoke rules")
    args = parser.parse_args()
    run(args.region, args.dry_run)


if __name__ == "__main__":
    main()
