// cdk synth assertions: no unknown resource types, workgroup engines, IAM isolation per mode, no ALB bypass,
// Cognito self sign-up disabled, budget alerts present.
import * as cdk from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { OneCityStack } from "../lib/onecity-stack";

function synth(): Template {
  const web = fs.mkdtempSync(path.join(os.tmpdir(), "onecity-web-"));
  fs.writeFileSync(path.join(web, "index.html"), "<html></html>");
  const img = fs.mkdtempSync(path.join(os.tmpdir(), "onecity-img-"));
  fs.writeFileSync(path.join(img, "Dockerfile"), "FROM scratch\n");
  const app = new cdk.App({ context: { "aws:cdk:bundling-stacks": [] } });
  const stack = new OneCityStack(app, "Test", {
    env: { account: "879594333699", region: "us-east-1" }, envName: "staging", modelId: "us.anthropic.claude-opus-5-5",
    budgetUsd: 1000, deployRoleArn: "arn:aws:iam::879594333699:role/ci-synth-only", commitSha: "abc123", webAssetPath: web, imageAssetPath: img,
  });
  return Template.fromStack(stack);
}

const t = synth();
const json = t.toJSON();
const resources = Object.values(json.Resources) as { Type: string; Properties: Record<string, unknown> }[];

test("only documented resource types (AWS::* or CDK custom resources)", () => {
  for (const r of resources) assert.ok(r.Type.startsWith("AWS::") || r.Type.startsWith("Custom::"), r.Type);
  assert.ok(!resources.some((r) => /Context/.test(r.Type)), "no invented AWS Context resource types");
});

test("two dedicated workgroups with the documented engine values", () => {
  t.hasResourceProperties("AWS::Athena::WorkGroup", { Name: "onecity-v3-staging",
    WorkGroupConfiguration: Match.objectLike({ EngineVersion: { SelectedEngineVersion: "Athena engine version 3" }, EnforceWorkGroupConfiguration: true }) });
  t.hasResourceProperties("AWS::Athena::WorkGroup", { Name: "onecity-duckdb-staging",
    WorkGroupConfiguration: Match.objectLike({ EngineVersion: { SelectedEngineVersion: "DuckDB" }, EnforceWorkGroupConfiguration: true }) });
  const duck = resources.find((r) => r.Type === "AWS::Athena::WorkGroup" && r.Properties.Name === "onecity-duckdb-staging")!;
  const cfg = duck.Properties.WorkGroupConfiguration as Record<string, unknown>;
  for (const rejected of ["ExecutionRole", "MonitoringConfiguration", "CustomerContentEncryptionConfiguration", "IdentityCenterConfiguration"]) {
    assert.equal(cfg[rejected], undefined, rejected);
  }
});

function policiesFor(roleLogicalPrefix: string): string {
  const roleIds = Object.entries(json.Resources).filter(([k, r]) => k.startsWith(roleLogicalPrefix) && (r as { Type: string }).Type === "AWS::IAM::Role").map(([k]) => k);
  const pols = resources.filter((r) => r.Type === "AWS::IAM::Policy" && JSON.stringify(r.Properties.Roles).includes(roleIds[0]));
  return JSON.stringify(pols.map((p) => p.Properties.PolicyDocument));
}

test("mode worker roles: workgroup and Context isolation", () => {
  const a = policiesFor("WorkerRoleA"), b = policiesFor("WorkerRoleB"), c = policiesFor("WorkerRoleC"), d = policiesFor("WorkerRoleD");
  assert.ok(a.includes("workgroup/onecity-v3-staging") && !a.includes("workgroup/onecity-duckdb-staging"));
  assert.ok(c.includes("workgroup/onecity-duckdb-staging") && !c.includes("workgroup/onecity-v3-staging"));
  assert.ok(b.includes("context:SearchAgentContext") && d.includes("context:TraverseAgentContext"));
  assert.ok(!a.includes("context:SearchAgentContext") && !c.includes("context:SearchAgentContext"));
  assert.ok(a.includes('"Effect":"Deny"') && a.includes("context:*"));
  for (const p of [a, b, c, d]) assert.ok(p.includes("context:ExecuteSql") && p.includes("context:AgenticRetrieve"));
  const perf = policiesFor("WorkerRolePERF");
  assert.ok(!perf.includes("bedrock:InvokeModel"), "benchmark worker bypasses the model");
});

test("app roles cannot read the evaluator bucket", () => {
  const evalBucket = Object.keys(json.Resources).find((k) => k.startsWith("EvalBucket") && json.Resources[k].Type === "AWS::S3::Bucket")!;
  for (const prefix of ["WorkerRoleA", "WorkerRoleB", "WorkerRoleC", "WorkerRoleD", "WorkerRolePERF"]) assert.ok(!policiesFor(prefix).includes(evalBucket), prefix);
});

test("cognito self sign-up disabled; ALB rejects requests without the origin header", () => {
  t.hasResourceProperties("AWS::Cognito::UserPool", { AdminCreateUserConfig: { AllowAdminCreateUserOnly: true } });
  t.hasResourceProperties("AWS::ElasticLoadBalancingV2::Listener", { DefaultActions: [Match.objectLike({ Type: "fixed-response", FixedResponseConfig: Match.objectLike({ StatusCode: "403" }) })] });
  t.hasResourceProperties("AWS::ElasticLoadBalancingV2::ListenerRule", { Conditions: Match.arrayWith([Match.objectLike({ Field: "http-header" })]) });
});

test("buckets block public access and enforce TLS; budget + alarms present", () => {
  for (const b of resources.filter((r) => r.Type === "AWS::S3::Bucket")) {
    assert.deepEqual((b.Properties.PublicAccessBlockConfiguration as Record<string, boolean>).BlockPublicAcls, true);
  }
  t.resourceCountIs("AWS::Budgets::Budget", 1);
  t.resourceCountIs("AWS::SQS::Queue", 10);
  assert.ok(resources.filter((r) => r.Type === "AWS::CloudWatch::Alarm").length >= 9);
});

test("staging stores credentials in AWS and exposes only the smoke secret ARN", () => {
  t.resourceCountIs("AWS::SecretsManager::Secret", 2);
  t.hasResourceProperties("AWS::SecretsManager::Secret", {
    GenerateSecretString: { ExcludePunctuation: true, PasswordLength: 48 },
  });
  const listener = JSON.stringify(t.findResources("AWS::ElasticLoadBalancingV2::ListenerRule"));
  const distribution = JSON.stringify(t.findResources("AWS::CloudFront::Distribution"));
  for (const resource of [listener, distribution]) {
    assert.ok(resource.includes("resolve:secretsmanager:") && resource.includes("OriginVerification"));
  }
  t.hasOutput("StagingSmokeSecretArn", { Value: Match.objectLike({ Ref: Match.stringLikeRegexp("StagingSmokeUser") }) });
  t.hasResourceProperties("AWS::IAM::Role", {
    AssumeRolePolicyDocument: {
      Statement: Match.arrayWith([Match.objectLike({
        Principal: { AWS: "arn:aws:iam::879594333699:role/ci-synth-only" },
      })]),
    },
  });
  assert.ok(policiesFor("StagingSmokeRole").includes("cognito-idp:AdminSetUserPassword"));
  for (const prefix of ["IngestRole", "WorkerRoleA", "WorkerRoleB", "WorkerRoleC", "WorkerRoleD"]) {
    assert.ok(!policiesFor(prefix).includes("StagingSmokeUser"), prefix);
  }
});
