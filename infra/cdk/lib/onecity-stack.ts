import * as cdk from "aws-cdk-lib";
import * as athena from "aws-cdk-lib/aws-athena";
import * as budgets from "aws-cdk-lib/aws-budgets";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as cloudwatch from "aws-cdk-lib/aws-cloudwatch";
import * as cwActions from "aws-cdk-lib/aws-cloudwatch-actions";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as ecs from "aws-cdk-lib/aws-ecs";
import * as elbv2 from "aws-cdk-lib/aws-elasticloadbalancingv2";
import * as iam from "aws-cdk-lib/aws-iam";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import * as secrets from "aws-cdk-lib/aws-secretsmanager";
import * as sns from "aws-cdk-lib/aws-sns";
import * as subs from "aws-cdk-lib/aws-sns-subscriptions";
import * as sqs from "aws-cdk-lib/aws-sqs";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import * as path from "path";

export interface OneCityStackProps extends cdk.StackProps {
  envName: string;
  modelId: string;
  budgetUsd: number;
  deployRoleArn?: string;
  alarmEmail?: string;
  commitSha: string;
  webAssetPath: string;
  imageAssetPath: string;
}

export const ENGINE_V3 = "Athena engine version 3";
export const ENGINE_DUCKDB = "DuckDB";
const WORKER_KEYS = ["A", "B", "C", "D", "PERF"] as const;
type WorkerKey = (typeof WORKER_KEYS)[number];
// config/modes.json truth table: which discovery path and engine each mode worker may reach.
const MODE_ACCESS: Record<WorkerKey, { context: boolean; v3: boolean; duckdb: boolean; bedrock: boolean }> = {
  A: { context: false, v3: true, duckdb: false, bedrock: true },
  B: { context: true, v3: true, duckdb: false, bedrock: true },
  C: { context: false, v3: false, duckdb: true, bedrock: true },
  D: { context: true, v3: false, duckdb: true, bedrock: true },
  PERF: { context: false, v3: true, duckdb: true, bedrock: false },
};

/**
 * OneCity SG single-environment stack (staging only, owner decision). One trunk, deploy-on-merge.
 * Preview services: the DuckDB workgroup uses the documented AWS::Athena::WorkGroup EngineVersion value
 * "DuckDB"; AWS Context resources have no CloudFormation type and are created by the scripted, idempotent
 * `onecity_ingest context-setup` SDK step (ADR-0005). No fake resource types are used.
 */
export class OneCityStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: OneCityStackProps) {
    super(scope, id, props);
    const env = props.envName;
    const wgV3 = `onecity-v3-${env}`;
    const wgDuck = `onecity-duckdb-${env}`;
    const removal = cdk.RemovalPolicy.RETAIN;

    // ---- Storage -------------------------------------------------------------------------------------
    const bucketDefaults: s3.BucketProps = {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      objectOwnership: s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
    };
    const dataBucket = new s3.Bucket(this, "DataBucket", { ...bucketDefaults, versioned: true, removalPolicy: removal });
    const artifactsBucket = new s3.Bucket(this, "ArtifactsBucket", {
      ...bucketDefaults, removalPolicy: removal,
      lifecycleRules: [
        { prefix: "checkpoints/", expiration: cdk.Duration.days(7) },
        { prefix: "benchmarks/", expiration: cdk.Duration.days(90) },
      ],
    });
    const athenaResults = new s3.Bucket(this, "AthenaResultsBucket", {
      ...bucketDefaults, removalPolicy: cdk.RemovalPolicy.DESTROY, autoDeleteObjects: true,
      lifecycleRules: [{ expiration: cdk.Duration.days(7) }],
    });
    // Evaluator-only: gold references and raw evaluation outputs. No app role can read it.
    const evalBucket = new s3.Bucket(this, "EvalBucket", { ...bucketDefaults, versioned: true, removalPolicy: removal });
    const webBucket = new s3.Bucket(this, "WebBucket", { ...bucketDefaults, removalPolicy: cdk.RemovalPolicy.DESTROY, autoDeleteObjects: true });

    const table = new dynamodb.Table(this, "RunsTable", {
      partitionKey: { name: "pk", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "sk", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      timeToLiveAttribute: "ttl",
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
      removalPolicy: removal,
    });

    // ---- Athena workgroups (dedicated, one per engine) -----------------------------------------------
    const v3Workgroup = new athena.CfnWorkGroup(this, "WorkgroupV3", {
      name: wgV3,
      description: "OneCity SG - Athena engine version 3 (result reuse never requested; queries must not override)",
      recursiveDeleteOption: true,
      state: "ENABLED",
      workGroupConfiguration: {
        engineVersion: { selectedEngineVersion: ENGINE_V3 },
        enforceWorkGroupConfiguration: true,
        publishCloudWatchMetricsEnabled: true,
        bytesScannedCutoffPerQuery: 20 * 1024 ** 3,
        resultConfiguration: {
          outputLocation: `s3://${athenaResults.bucketName}/v3/`,
          encryptionConfiguration: { encryptionOption: "SSE_S3" },
        },
      },
    });
    const duckWorkgroup = new athena.CfnWorkGroup(this, "WorkgroupDuckDB", {
      name: wgDuck,
      description: "OneCity SG - Amazon Athena powered by DuckDB (preview); managed query results; no reuse",
      recursiveDeleteOption: true,
      state: "ENABLED",
      workGroupConfiguration: {
        // Documented value (duckdb-workgroups.html). Rejected settings (ExecutionRole, MonitoringConfiguration,
        // CustomerContentEncryptionConfiguration, IdentityCenter, S3 Access Grants) are deliberately not set.
        engineVersion: { selectedEngineVersion: ENGINE_DUCKDB },
        enforceWorkGroupConfiguration: true,
        publishCloudWatchMetricsEnabled: true,
        bytesScannedCutoffPerQuery: 20 * 1024 ** 3,
      },
    });
    const wgArn = (name: string) => `arn:aws:athena:${this.region}:${this.account}:workgroup/${name}`;

    // ---- Queues ----------------------------------------------------------------------------------------
    const queues = {} as Record<WorkerKey, sqs.Queue>;
    const dlqs = {} as Record<WorkerKey, sqs.Queue>;
    for (const k of WORKER_KEYS) {
      dlqs[k] = new sqs.Queue(this, `Dlq${k}`, { retentionPeriod: cdk.Duration.days(14), encryption: sqs.QueueEncryption.SQS_MANAGED, enforceSSL: true });
      queues[k] = new sqs.Queue(this, `Queue${k}`, {
        visibilityTimeout: cdk.Duration.seconds(120), encryption: sqs.QueueEncryption.SQS_MANAGED, enforceSSL: true,
        deadLetterQueue: { queue: dlqs[k], maxReceiveCount: 5 },
      });
    }

    // ---- Auth (Cognito, self sign-up disabled, admin-created users only) ------------------------------
    const userPool = new cognito.UserPool(this, "UserPool", {
      selfSignUpEnabled: false,
      signInAliases: { username: true, email: true },
      passwordPolicy: { minLength: 14, requireDigits: true, requireLowercase: true, requireUppercase: true, requireSymbols: true },
      accountRecovery: cognito.AccountRecovery.NONE,
      mfa: cognito.Mfa.OPTIONAL,
      mfaSecondFactor: { sms: false, otp: true },
      removalPolicy: removal,
    });
    const userPoolClient = userPool.addClient("WebClient", {
      generateSecret: false,
      authFlows: { userPassword: true, userSrp: true },
      accessTokenValidity: cdk.Duration.hours(1),
      idTokenValidity: cdk.Duration.hours(1),
      preventUserExistenceErrors: true,
    });
    new cognito.CfnUserPoolGroup(this, "AdminGroup", { userPoolId: userPool.userPoolId, groupName: "admin", description: "Benchmark and evaluator access" });

    const originVerification = new secrets.Secret(this, "OriginVerification", {
      description: "OneCity SG CloudFront to ALB origin header",
      generateSecretString: { passwordLength: 48, excludePunctuation: true },
    });
    // CDK emits a Secrets Manager dynamic reference. CloudFormation resolves it for both resources.
    const originVerifyHeader = originVerification.secretValue.unsafeUnwrap();

    // ---- Network / compute -----------------------------------------------------------------------------
    // Public subnets only (no NAT gateway cost); tasks accept traffic only from the ALB security group.
    const vpc = new ec2.Vpc(this, "Vpc", { availabilityZones: [`${this.region}a`, `${this.region}b`], natGateways: 0, subnetConfiguration: [{ name: "public", subnetType: ec2.SubnetType.PUBLIC }] });
    const cluster = new ecs.Cluster(this, "Cluster", { vpc, containerInsightsV2: ecs.ContainerInsights.ENABLED });
    const image = ecs.ContainerImage.fromAsset(path.resolve(__dirname, "..", "..", props.imageAssetPath), {
      file: "Dockerfile", exclude: ["apps/web/node_modules", "infra/cdk/node_modules", "infra/cdk/cdk.out", ".git", "docs/evidence"],
    });
    const logGroup = new logs.LogGroup(this, "AppLogs", { retention: logs.RetentionDays.ONE_MONTH, removalPolicy: cdk.RemovalPolicy.DESTROY });
    const queueUrls = Object.fromEntries((["A", "B", "C", "D"] as const).map((k) => [k, queues[k].queueUrl]));
    const commonEnv: Record<string, string> = {
      ONECITY_ENV: env,
      ONECITY_ADAPTERS: "live",
      ONECITY_AUTH: "cognito",
      ONECITY_STORE: "dynamodb",
      ONECITY_TABLE: table.tableName,
      ONECITY_ARTIFACTS_BUCKET: artifactsBucket.bucketName,
      ONECITY_DATA_BUCKET: dataBucket.bucketName,
      ONECITY_MODE_QUEUE_URLS: cdk.Stack.of(this).toJsonString(queueUrls),
      ONECITY_PERF_QUEUE_URL: queues.PERF.queueUrl,
      ONECITY_WORKGROUP_V3: wgV3,
      ONECITY_WORKGROUP_DUCKDB: wgDuck,
      ONECITY_MODEL_ID: props.modelId,
      ONECITY_COGNITO_USER_POOL_ID: userPool.userPoolId,
      ONECITY_COGNITO_CLIENT_ID: userPoolClient.userPoolClientId,
      ONECITY_COMMIT_SHA: props.commitSha,
      AWS_REGION: this.region,
    };

    const releaseRead = (role: iam.IRole) => {
      dataBucket.grantRead(role, "releases/*");
      role.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["s3:ListBucket"], resources: [dataBucket.bucketArn], conditions: { StringLike: { "s3:prefix": ["releases/*"] } } }));
    };
    const glueRead = new iam.PolicyStatement({
      actions: ["glue:GetDatabase", "glue:GetTable", "glue:GetTables", "glue:GetPartition", "glue:GetPartitions"],
      resources: [
        `arn:aws:glue:${this.region}:${this.account}:catalog`,
        `arn:aws:glue:${this.region}:${this.account}:database/onecity_*`,
        `arn:aws:glue:${this.region}:${this.account}:table/onecity_*/*`,
      ],
    });
    const denyManagedRetrieval = new iam.PolicyStatement({
      effect: iam.Effect.DENY, actions: ["context:AgenticRetrieve", "context:AgenticRetrieveStream", "context:ExecuteSql"], resources: ["*"],
    });
    const athenaQuery = (workgroups: string[]) => new iam.PolicyStatement({
      actions: ["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults", "athena:GetQueryResultStream",
        "athena:StopQueryExecution", "athena:GetWorkGroup"],
      resources: workgroups.map(wgArn),
    });

    // API service --------------------------------------------------------------------------------------
    const apiTask = new ecs.FargateTaskDefinition(this, "ApiTask", { cpu: 512, memoryLimitMiB: 1024, runtimePlatform: { cpuArchitecture: ecs.CpuArchitecture.ARM64 } });
    table.grantReadWriteData(apiTask.taskRole);
    artifactsBucket.grantRead(apiTask.taskRole);
    releaseRead(apiTask.taskRole);
    for (const q of Object.values(queues)) q.grantSendMessages(apiTask.taskRole);
    apiTask.taskRole.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["athena:GetWorkGroup"], resources: [wgArn(wgV3), wgArn(wgDuck)] }));
    apiTask.taskRole.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["context:GetAgentContext"], resources: ["*"] }));
    apiTask.taskRole.addToPrincipalPolicy(denyManagedRetrieval);
    apiTask.addContainer("api", {
      image, command: ["uvicorn", "onecity_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--timeout-keep-alive", "75"],
      environment: commonEnv, portMappings: [{ containerPort: 8000 }],
      logging: ecs.LogDrivers.awsLogs({ logGroup, streamPrefix: "api" }),
      healthCheck: { command: ["CMD-SHELL", "python -c \"import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health')\""], interval: cdk.Duration.seconds(30) },
    });
    const albSg = new ec2.SecurityGroup(this, "AlbSg", { vpc, allowAllOutbound: true, description: "ALB: CloudFront origin-facing prefix list only" });
    const cfPrefixList = new cr.AwsCustomResource(this, "CloudFrontPrefixList", {
      onUpdate: {
        service: "EC2", action: "describeManagedPrefixLists",
        parameters: { Filters: [{ Name: "prefix-list-name", Values: ["com.amazonaws.global.cloudfront.origin-facing"] }] },
        physicalResourceId: cr.PhysicalResourceId.of("cloudfront-origin-facing"),
      },
      policy: cr.AwsCustomResourcePolicy.fromSdkCalls({ resources: cr.AwsCustomResourcePolicy.ANY_RESOURCE }),
      installLatestAwsSdk: false,
    });
    albSg.addIngressRule(ec2.Peer.prefixList(cfPrefixList.getResponseField("PrefixLists.0.PrefixListId")), ec2.Port.tcp(80), "CloudFront only");
    const alb = new elbv2.ApplicationLoadBalancer(this, "Alb", { vpc, internetFacing: true, securityGroup: albSg, idleTimeout: cdk.Duration.seconds(120), dropInvalidHeaderFields: true });
    const apiSvcSg = new ec2.SecurityGroup(this, "ApiSvcSg", { vpc, allowAllOutbound: true });
    apiSvcSg.addIngressRule(albSg, ec2.Port.tcp(8000), "ALB to API");
    const apiService = new ecs.FargateService(this, "ApiService", {
      cluster, taskDefinition: apiTask, desiredCount: 1, assignPublicIp: true, securityGroups: [apiSvcSg],
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC }, circuitBreaker: { rollback: true }, minHealthyPercent: 100,
    });
    const listener = alb.addListener("Http", { port: 80, open: false, defaultAction: elbv2.ListenerAction.fixedResponse(403, { contentType: "text/plain", messageBody: "Forbidden" }) });
    const tg = new elbv2.ApplicationTargetGroup(this, "ApiTargets", {
      vpc, port: 8000, protocol: elbv2.ApplicationProtocol.HTTP, targets: [apiService], deregistrationDelay: cdk.Duration.seconds(30),
      healthCheck: { path: "/api/v1/health", healthyHttpCodes: "200" },
    });
    // Requests without the CloudFront-injected secret header are rejected (no ALB origin bypass).
    listener.addAction("FromCloudFront", {
      priority: 10, conditions: [elbv2.ListenerCondition.httpHeader("X-Origin-Verify", [originVerifyHeader])],
      action: elbv2.ListenerAction.forward([tg]),
    });

    // Worker services: one per mode queue, each with an isolated task role ----------------------------
    const workerRoles = {} as Record<WorkerKey, iam.Role>;
    const bedrockResources = [
      `arn:aws:bedrock:${this.region}:${this.account}:inference-profile/${props.modelId}`,
      `arn:aws:bedrock:*::foundation-model/${props.modelId.replace(/^(us|global|eu|apac)\./, "")}`,
    ];
    for (const k of WORKER_KEYS) {
      const access = MODE_ACCESS[k];
      const role = new iam.Role(this, `WorkerRole${k}`, { assumedBy: new iam.ServicePrincipal("ecs-tasks.amazonaws.com"), description: `OneCity worker ${k}` });
      workerRoles[k] = role;
      table.grantReadWriteData(role);
      artifactsBucket.grantReadWrite(role, "checkpoints/*");
      artifactsBucket.grantReadWrite(role, "benchmarks/*");
      releaseRead(role);
      role.addToPrincipalPolicy(glueRead);
      queues[k].grantConsumeMessages(role);
      for (const m of ["A", "B", "C", "D"] as const) queues[m].grantSendMessages(role); // sequential compare hand-off
      const wgs = [...(access.v3 ? [wgV3] : []), ...(access.duckdb ? [wgDuck] : [])];
      role.addToPrincipalPolicy(athenaQuery(wgs));
      if (access.v3) athenaResults.grantReadWrite(role, "v3/*");
      if (access.v3) role.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["s3:GetBucketLocation", "s3:ListBucket"], resources: [athenaResults.bucketArn] }));
      if (access.context) {
        role.addToPrincipalPolicy(new iam.PolicyStatement({
          actions: ["context:SearchAgentContext", "context:TraverseAgentContext"],
          resources: [`arn:aws:context:${this.region}:${this.account}:agent-context/*`],
        }));
      } else {
        // Baseline roles hold no Context capability at all; explicit deny guards against later drift.
        role.addToPrincipalPolicy(new iam.PolicyStatement({ effect: iam.Effect.DENY, actions: ["context:*"], resources: ["*"] }));
      }
      role.addToPrincipalPolicy(denyManagedRetrieval);
      if (access.bedrock) role.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"], resources: bedrockResources }));
      const task = new ecs.FargateTaskDefinition(this, `WorkerTask${k}`, { cpu: 512, memoryLimitMiB: 1024, taskRole: role, runtimePlatform: { cpuArchitecture: ecs.CpuArchitecture.ARM64 } });
      task.addContainer("worker", {
        image, command: ["python", "-m", "onecity_worker.main"], environment: { ...commonEnv, ONECITY_WORKER_MODE: k },
        logging: ecs.LogDrivers.awsLogs({ logGroup, streamPrefix: `worker-${k}` }),
      });
      const svcSg = new ec2.SecurityGroup(this, `WorkerSg${k}`, { vpc, allowAllOutbound: true, description: "egress only" });
      new ecs.FargateService(this, `WorkerService${k}`, {
        cluster, taskDefinition: task, desiredCount: 1, assignPublicIp: true, securityGroups: [svcSg],
        vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC }, circuitBreaker: { rollback: true }, minHealthyPercent: 0,
      });
    }

    // Admin / evaluator / Context ingestion roles ------------------------------------------------------
    const ingestRole = new iam.Role(this, "IngestRole", { assumedBy: new iam.AccountPrincipal(this.account), description: "make ingest: writes raw + releases, creates release Glue DB" });
    dataBucket.grantReadWrite(ingestRole);
    ingestRole.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["ssm:GetParameter"], resources: [`arn:aws:ssm:${this.region}:${this.account}:parameter/one-city-sg/lta-key`] }));
    ingestRole.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ["glue:CreateDatabase", "glue:CreateTable", "glue:BatchCreatePartition", "glue:GetDatabase", "glue:GetTable", "glue:GetTables", "glue:GetPartitions"],
      resources: glueRead.resources,
    }));
    const contextIngestionRole = new iam.Role(this, "ContextIngestionRole", {
      assumedBy: new iam.ServicePrincipal("context.amazonaws.com"), description: "AWS Context reads the frozen Glue release DB",
    });
    contextIngestionRole.addToPrincipalPolicy(glueRead);
    releaseRead(contextIngestionRole);
    ingestRole.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ["context:CreateConnection", "context:GetConnection", "context:CreateAgentContext", "context:GetAgentContext", "context:ListAgentContexts", "context:ListOntologies", "context:PassConnection",
        "context:StartTask", "context:GetTask", "context:ListChangeSets", "context:SearchAgentContext", "context:TraverseAgentContext", "context:TagResource"],
      resources: ["*"],
    }));
    ingestRole.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["iam:PassRole"], resources: [contextIngestionRole.roleArn] }));
    ingestRole.addToPrincipalPolicy(denyManagedRetrieval);
    const evaluatorRole = new iam.Role(this, "EvaluatorRole", { assumedBy: new iam.AccountPrincipal(this.account), description: "Offline references, scoring, reports, cost reads" });
    evalBucket.grantReadWrite(evaluatorRole);
    releaseRead(evaluatorRole);
    artifactsBucket.grantRead(evaluatorRole);
    webBucket.grantReadWrite(evaluatorRole, "evaluation/*"); // publish report (scores only, no reference SQL)
    evaluatorRole.addToPrincipalPolicy(new iam.PolicyStatement({ actions: ["ce:GetCostAndUsage"], resources: ["*"] }));

    // ---- Edge (CloudFront + S3 static + /api/* to ALB) -----------------------------------------------
    const rewrite = new cloudfront.Function(this, "SpaRewrite", {
      runtime: cloudfront.FunctionRuntime.JS_2_0,
      code: cloudfront.FunctionCode.fromInline(`function handler(event){var r=event.request;var u=r.uri;
if(u.indexOf('/runs/')===0&&u.indexOf('/runs/_/')!==0){r.uri='/runs/_/index.html';return r;}
if(u.endsWith('/')){r.uri=u+'index.html';}else if(u.indexOf('.')===-1){r.uri=u+'/index.html';}return r;}`),
    });
    const headers = new cloudfront.ResponseHeadersPolicy(this, "SecurityHeaders", {
      securityHeadersBehavior: {
        contentTypeOptions: { override: true },
        frameOptions: { frameOption: cloudfront.HeadersFrameOption.DENY, override: true },
        referrerPolicy: { referrerPolicy: cloudfront.HeadersReferrerPolicy.NO_REFERRER, override: true },
        strictTransportSecurity: { accessControlMaxAge: cdk.Duration.days(365), includeSubdomains: true, override: true },
        contentSecurityPolicy: {
          contentSecurityPolicy: `default-src 'self'; connect-src 'self' https://cognito-idp.${this.region}.amazonaws.com; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'`,
          override: true,
        },
      },
    });
    const distribution = new cloudfront.Distribution(this, "Distribution", {
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(webBucket),
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        functionAssociations: [{ function: rewrite, eventType: cloudfront.FunctionEventType.VIEWER_REQUEST }],
        responseHeadersPolicy: headers,
      },
      additionalBehaviors: {
        "/api/*": {
          origin: new origins.LoadBalancerV2Origin(alb, {
            protocolPolicy: cloudfront.OriginProtocolPolicy.HTTP_ONLY, readTimeout: cdk.Duration.seconds(60), keepaliveTimeout: cdk.Duration.seconds(60),
            customHeaders: { "X-Origin-Verify": originVerifyHeader },
          }),
          viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
          allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
          cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
          originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          responseHeadersPolicy: headers,
        },
      },
      defaultRootObject: "index.html",
      comment: `OneCity SG ${env} - independent technology showcase`,
    });
    new s3deploy.BucketDeployment(this, "WebDeployment", {
      destinationBucket: webBucket,
      sources: [
        s3deploy.Source.asset(path.resolve(__dirname, "..", "..", props.webAssetPath)),
        s3deploy.Source.jsonData("config.json", { cognitoRegion: this.region, cognitoClientId: userPoolClient.userPoolClientId, commitSha: props.commitSha }),
      ],
      exclude: ["evaluation/*"],
      prune: true,
      distribution,
      distributionPaths: ["/*"],
    });

    // ---- Observability & cost ---------------------------------------------------------------------------
    const topic = new sns.Topic(this, "Alarms", { displayName: `OneCity SG ${env} alarms` });
    if (props.alarmEmail) topic.addSubscription(new subs.EmailSubscription(props.alarmEmail));
    const alarm = (id: string, metric: cloudwatch.IMetric, threshold: number, desc: string) => {
      const a = new cloudwatch.Alarm(this, id, { metric, threshold, evaluationPeriods: 1, alarmDescription: desc,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD, treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING });
      a.addAlarmAction(new cwActions.SnsAction(topic));
      return a;
    };
    for (const k of WORKER_KEYS) alarm(`DlqDepth${k}`, dlqs[k].metricApproximateNumberOfMessagesVisible({ period: cdk.Duration.minutes(5) }), 1, `Worker ${k} DLQ has messages`);
    const metricFilter = (id: string, pattern: string, name: string) => new logs.MetricFilter(this, id, {
      logGroup, metricNamespace: "OneCitySg", metricName: name, filterPattern: logs.FilterPattern.literal(pattern), metricValue: "1", defaultValue: 0,
    }).metric({ statistic: "Sum", period: cdk.Duration.minutes(5) });
    alarm("FailedRuns", metricFilter("FailedRunsFilter", '{ $.event = "run_finalized" && $.status = "failed" }', "FailedRuns"), 3, "3+ failed runs in 5 minutes");
    alarm("Throttling", metricFilter("ThrottleFilter", '{ $.event = "run_finalized" && $.error_code = "THROTTLED" }', "ThrottledRuns"), 1, "Service throttling observed");
    alarm("ApiLatency", tg.metrics.targetResponseTime({ statistic: "p95", period: cdk.Duration.minutes(5) }), 5, "API p95 latency >= 5s (SSE excluded by design of keepalives)");
    alarm("Api5xx", alb.metrics.httpCodeTarget(elbv2.HttpCodeTarget.TARGET_5XX_COUNT, { period: cdk.Duration.minutes(5) }), 5, "API 5xx");
    new budgets.CfnBudget(this, "Budget", {
      budget: { budgetName: `onecity-sg-${env}`, budgetType: "COST", timeUnit: "MONTHLY", budgetLimit: { amount: props.budgetUsd, unit: "USD" },
        costFilters: { TagKeyValue: ["user:project$onecity-sg"] } },
      notificationsWithSubscribers: [50, 80, 100].map((pct) => ({
        notification: { notificationType: "ACTUAL", comparisonOperator: "GREATER_THAN", threshold: pct, thresholdType: "PERCENTAGE" },
        subscribers: [{ subscriptionType: "SNS", address: topic.topicArn }],
      })),
    });
    topic.addToResourcePolicy(new iam.PolicyStatement({ actions: ["sns:Publish"], principals: [new iam.ServicePrincipal("budgets.amazonaws.com")], resources: [topic.topicArn] }));

    // ---- Outputs (deployment evidence) -------------------------------------------------------------------
    const out = (id: string, value: string) => new cdk.CfnOutput(this, `Out${id}`, { value, key: id });
    out("Url", `https://${distribution.distributionDomainName}`);
    out("UserPoolId", userPool.userPoolId);
    out("UserPoolClientId", userPoolClient.userPoolClientId);
    out("DataBucket", dataBucket.bucketName);
    out("EvalBucket", evalBucket.bucketName);
    out("WebBucket", webBucket.bucketName);
    out("ArtifactsBucket", artifactsBucket.bucketName);
    out("RunsTable", table.tableName);
    out("WorkgroupV3", v3Workgroup.name);
    out("WorkgroupDuckDB", duckWorkgroup.name);
    out("IngestRoleArn", ingestRole.roleArn);
    out("EvaluatorRoleArn", evaluatorRole.roleArn);
    out("ContextIngestionRoleArn", contextIngestionRole.roleArn);
    const smokeUser = env === "staging" ? new secrets.Secret(this, "StagingSmokeUser", {
      description: "Dedicated OneCity SG staging smoke-test login",
      generateSecretString: {
        secretStringTemplate: JSON.stringify({ username: "onecity-staging-smoke" }),
        generateStringKey: "password",
        passwordLength: 32,
        requireEachIncludedType: true,
      },
    }) : undefined;
    if (smokeUser) out("StagingSmokeSecretArn", smokeUser.secretArn);
    if (smokeUser && props.deployRoleArn) {
      const smokeRole = new iam.Role(this, "StagingSmokeRole", {
        assumedBy: new iam.ArnPrincipal(props.deployRoleArn),
        description: "Prepare and verify the OneCity SG staging deployment",
      });
      smokeUser.grantRead(smokeRole);
      dataBucket.grantRead(smokeRole, "releases/*");
      smokeRole.addToPrincipalPolicy(new iam.PolicyStatement({
        actions: ["cognito-idp:AdminGetUser", "cognito-idp:AdminCreateUser", "cognito-idp:AdminSetUserPassword"],
        resources: [userPool.userPoolArn],
      }));
      smokeRole.addToPrincipalPolicy(new iam.PolicyStatement({
        actions: ["context:GetAgentContext", "context:SearchAgentContext", "context:TraverseAgentContext"],
        resources: [this.formatArn({ service: "context", resource: "agent-context", resourceName: "*", arnFormat: cdk.ArnFormat.SLASH_RESOURCE_NAME })],
      }));
      smokeRole.addToPrincipalPolicy(new iam.PolicyStatement({
        actions: ["context:GetConnection"],
        resources: [this.formatArn({ service: "context", resource: "connection", resourceName: "*", arnFormat: cdk.ArnFormat.SLASH_RESOURCE_NAME })],
      }));
      smokeRole.addToPrincipalPolicy(new iam.PolicyStatement({
        actions: ["sts:AssumeRole"],
        resources: [ingestRole.roleArn],
      }));
      out("StagingSmokeRoleArn", smokeRole.roleArn);
    }
    out("CommitSha", props.commitSha);
  }
}
