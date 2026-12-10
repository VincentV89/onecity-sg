#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import { OneCityStack } from "../lib/onecity-stack";

const app = new cdk.App();
const envName = app.node.tryGetContext("env") ?? "staging";
new OneCityStack(app, `OneCitySg-${envName}`, {
  env: { account: app.node.tryGetContext("account"), region: app.node.tryGetContext("region") },
  envName,
  modelId: app.node.tryGetContext("modelId"),
  budgetUsd: Number(app.node.tryGetContext("budgetUsd")),
  deployRoleArn: app.node.tryGetContext("deployRoleArn") ?? process.env.AWS_DEPLOY_ROLE_ARN,
  alarmEmail: app.node.tryGetContext("alarmEmail") ?? process.env.ALARM_EMAIL,
  commitSha: app.node.tryGetContext("commitSha") ?? process.env.GITHUB_SHA ?? "local",
  webAssetPath: app.node.tryGetContext("webAssetPath") ?? "../../apps/web/out",
  imageAssetPath: app.node.tryGetContext("imageAssetPath") ?? "../..",
});
cdk.Tags.of(app).add("project", "onecity-sg");
cdk.Tags.of(app).add("environment", envName);
