#!/bin/bash
# ============================================================
# STEP 0 — Set up a spending budget + alert BEFORE creating
# anything else. This deployment is funded by the $200/30-day
# Azure free trial credit — the sizing in this infra/ folder
# (zone-redundant HA Postgres + autoscaling Container Apps)
# costs roughly $210-270/month, which means running it
# continuously will likely exhaust the $200 credit before the
# 30-day trial window ends. This script doesn't prevent that —
# it just makes sure you get emailed before it happens instead
# of finding out when resources get disabled.
#
# Run this FIRST, before 01_create_resource_group.sh.
# ============================================================

set -e

SUBSCRIPTION_ID=$(az account show --query id -o tsv)
BUDGET_NAME="text2sql-trial-budget"
BUDGET_AMOUNT=180          # a little under the $200 cap, on purpose
START_DATE=$(date -u +%Y-%m-01)
END_DATE=$(date -u -d "+1 month" +%Y-%m-01 2>/dev/null || date -u -v+1m +%Y-%m-01)

echo "Enter the email address to receive budget alerts:"
read -r ALERT_EMAIL

cat > /tmp/budget.json <<EOF
{
  "category": "Cost",
  "amount": $BUDGET_AMOUNT,
  "timeGrain": "Monthly",
  "timePeriod": {
    "startDate": "$START_DATE",
    "endDate": "$END_DATE"
  },
  "notifications": {
    "Actual_50Percent": {
      "enabled": true,
      "operator": "GreaterThanOrEqualTo",
      "threshold": 50,
      "contactEmails": ["$ALERT_EMAIL"],
      "thresholdType": "Actual"
    },
    "Actual_80Percent": {
      "enabled": true,
      "operator": "GreaterThanOrEqualTo",
      "threshold": 80,
      "contactEmails": ["$ALERT_EMAIL"],
      "thresholdType": "Actual"
    },
    "Actual_100Percent": {
      "enabled": true,
      "operator": "GreaterThanOrEqualTo",
      "threshold": 100,
      "contactEmails": ["$ALERT_EMAIL"],
      "thresholdType": "Actual"
    }
  }
}
EOF

echo "Creating budget: $BUDGET_NAME (\$$BUDGET_AMOUNT/month, alerts at 50/80/100%)..."
az consumption budget create-with-json \
    --budget-name "$BUDGET_NAME" \
    --json-file /tmp/budget.json \
    2>/dev/null || \
az rest --method PUT \
    --url "https://management.azure.com/subscriptions/${SUBSCRIPTION_ID}/providers/Microsoft.Consumption/budgets/${BUDGET_NAME}?api-version=2023-11-01" \
    --body @/tmp/budget.json

rm -f /tmp/budget.json

echo ""
echo "✅ Budget alert configured"
echo "   Threshold: \$${BUDGET_AMOUNT}/month, alerts to $ALERT_EMAIL at 50%/80%/100%"
echo ""
echo "⚠️  IMPORTANT — trial math, read this:"
echo "   This infra's sizing (zone-redundant HA Postgres + autoscaling"
echo "   Container Apps) costs roughly \$210-270/month if run continuously."
echo "   Your \$200 credit will likely run out BEFORE day 30 at that rate."
echo "   Either:"
echo "     a) Accept it and plan to decide (upgrade to pay-as-you-go, or"
echo "        tear down) around day 20-25, or"
echo "     b) Run infra/azure/02_create_postgres_flexible.sh WITHOUT"
echo "        --high-availability, and edit 11_deploy_container_apps.sh's"
echo "        --max-replicas down (e.g. backend 10 -> 3) for the trial"
echo "        period — cuts cost meaningfully, upgrade back once you're"
echo "        past the trial and paying normally."
echo ""
echo "Also note: free trial subscriptions can carry lower default vCPU"
echo "quotas than pay-as-you-go — if a later script fails on a quota"
echo "error, request a quota increase in the Azure Portal before retrying."
echo ""
echo "Next: Run 01_create_resource_group.sh"
