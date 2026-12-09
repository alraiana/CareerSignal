# Connect the deployed app to RDS and Neo4j (run in CloudShell, region us-east-2)

## 1. Neo4j secret (one JSON secret, keys: uri, user, password)
aws secretsmanager create-secret --name careersignal/neo4j --secret-string '{"uri":"neo4j+s://XXXX.databases.neo4j.io","user":"neo4j","password":"PASTE"}'
# -> note the ARN. If your credentials file has a different NEO4J_USERNAME, use that for "user".

## 2. Find the RDS endpoint and its Secrets Manager ARN
aws rds describe-db-instances --db-instance-identifier careersignal-db --query 'DBInstances[0].[Endpoint.Address,MasterUserSecret.SecretArn,VpcSecurityGroups[0].VpcSecurityGroupId]' --output text
# -> three values: endpoint, secret ARN, RDS security group id
# If MasterUserSecret is None (you set the password yourself), create a secret instead:
# aws secretsmanager create-secret --name careersignal/rds --secret-string '{"username":"admin","password":"PASTE"}'

## 3. Let the ECS execution role read both secrets
aws iam put-role-policy --role-name ecsTaskExecutionRole --policy-name careersignal-read-secrets --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"secretsmanager:GetSecretValue","Resource":["<RDS_SECRET_ARN>","<NEO4J_SECRET_ARN>"]}]}'

## 4. Allow the app's security group to reach RDS on 3306
aws ecs describe-services --cluster careersignal --services careersignal-app --query 'services[0].networkConfiguration.awsvpcConfiguration.securityGroups' --output text
# -> app security group id
aws ec2 authorize-security-group-ingress --group-id <RDS_SG_ID> --protocol tcp --port 3306 --source-group <APP_SG_ID>

## 5. Replace <RDS_ENDPOINT>, <RDS_SECRET_ARN>, <NEO4J_SECRET_ARN> in infra/task-definition.json, commit, push to main.
