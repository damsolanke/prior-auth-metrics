param location string
param tags object
param hostingPlanName string
param functionAppName string

@description('Storage account for the Functions host, the deployment package and the public container.')
param publicStorageName string

@description('Storage account holding the incoming and processed containers.')
param intakeStorageName string

param deploymentContainerName string
param appInsightsName string
param sqlServerFqdn string
param sqlDatabaseName string
param planName string
param contractNumber string

@description('Year to publish. Empty means the previous calendar year.')
param reportingYear string = ''

@description('NCRONTAB schedule (UTC) for the daily run.')
param metricsSchedule string

@description('Upper bound on instances. The job is small, so a low ceiling also caps cost.')
@minValue(1)
@maxValue(1000)
param maximumInstanceCount int = 10

@allowed([
  512
  2048
  4096
])
param instanceMemoryMB int = 2048

var roleIds = {
  storageBlobDataOwner: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  storageBlobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  storageTableDataContributor: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
  monitoringMetricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
}

resource publicStorage 'Microsoft.Storage/storageAccounts@2025-06-01' existing = {
  name: publicStorageName
}

resource intakeStorage 'Microsoft.Storage/storageAccounts@2025-06-01' existing = {
  name: intakeStorageName
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

resource hostingPlan 'Microsoft.Web/serverfarms@2025-03-01' = {
  name: hostingPlanName
  location: location
  tags: tags
  kind: 'functionapp'
  sku: {
    name: 'FC1'
    tier: 'FlexConsumption'
  }
  properties: {
    reserved: true
  }
}

resource site 'Microsoft.Web/sites@2025-03-01' = {
  name: functionAppName
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: hostingPlan.id
    httpsOnly: true
    siteConfig: {
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      http20Enabled: true
    }
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${publicStorage.properties.primaryEndpoints.blob}${deploymentContainerName}'
          authentication: {
            type: 'SystemAssignedIdentity'
          }
        }
      }
      scaleAndConcurrency: {
        maximumInstanceCount: maximumInstanceCount
        instanceMemoryMB: instanceMemoryMB
      }
      runtime: {
        name: 'python'
        version: '3.11'
      }
    }
  }
}

resource appSettings 'Microsoft.Web/sites/config@2025-03-01' = {
  parent: site
  name: 'appsettings'
  properties: {
    AzureWebJobsStorage__accountName: publicStorage.name
    AzureWebJobsStorage__credential: 'managedidentity'
    APPLICATIONINSIGHTS_CONNECTION_STRING: appInsights.properties.ConnectionString
    APPLICATIONINSIGHTS_AUTHENTICATION_STRING: 'Authorization=AAD'
    METRICS_SCHEDULE: metricsSchedule
    SQL_SERVER: sqlServerFqdn
    SQL_DATABASE: sqlDatabaseName
    SQL_ODBC_DRIVER: 'ODBC Driver 18 for SQL Server'
    PUBLIC_BLOB_ENDPOINT: publicStorage.properties.primaryEndpoints.blob
    INTAKE_BLOB_ENDPOINT: intakeStorage.properties.primaryEndpoints.blob
    PUBLIC_CONTAINER: 'public'
    INCOMING_CONTAINER: 'incoming'
    PROCESSED_CONTAINER: 'processed'
    PLAN_NAME: planName
    CONTRACT_NUMBER: contractNumber
    REPORTING_YEAR: reportingYear
    REPORT_TIMEZONE: 'America/Chicago'
    DATA_IS_SYNTHETIC: 'true'
  }
}

// Deployments use the pipeline's Entra identity, so publishing passwords stay off.
resource ftpCredentials 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2025-03-01' = {
  parent: site
  name: 'ftp'
  properties: {
    allow: false
  }
}

resource scmCredentials 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2025-03-01' = {
  parent: site
  name: 'scm'
  properties: {
    allow: false
  }
}

// The Functions docs list Blob Data Owner as the minimum for the host's own
// storage (timer locks, keys) and Table Data Contributor for its diagnostic events.
resource hostBlobOwner 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(publicStorage.id, site.id, roleIds.storageBlobDataOwner)
  scope: publicStorage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.storageBlobDataOwner)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource hostTableContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(publicStorage.id, site.id, roleIds.storageTableDataContributor)
  scope: publicStorage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.storageTableDataContributor)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource intakeBlobContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(intakeStorage.id, site.id, roleIds.storageBlobDataContributor)
  scope: intakeStorage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.storageBlobDataContributor)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource telemetryPublisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appInsights.id, site.id, roleIds.monitoringMetricsPublisher)
  scope: appInsights
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.monitoringMetricsPublisher)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

output name string = site.name
output principalId string = site.identity.principalId
output defaultHostname string = site.properties.defaultHostName
