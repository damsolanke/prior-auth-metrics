// Prior authorization metrics site for a fictional Medicare Advantage plan.
// Deploy to an existing resource group:
//   az deployment group create -g <rg> -f infra/main.bicep -p infra/main.parameters.json \
//     -p sqlAdminLogin=<upn-or-group> sqlAdminObjectId=<object-id>

targetScope = 'resourceGroup'

@description('Region for every resource. Static Web Apps is not offered in South Central US, so everything sits in Central US.')
param location string = 'centralus'

@description('Short lowercase prefix for resource names.')
@minLength(3)
@maxLength(10)
param namePrefix string = 'lsshpa'

@description('Display name or UPN of the Microsoft Entra user or group that administers the SQL server.')
param sqlAdminLogin string

@description('Object ID of that Entra user or group.')
param sqlAdminObjectId string

@allowed([
  'User'
  'Group'
  'Application'
])
param sqlAdminPrincipalType string = 'User'

@description('Public IPv4 address to let through the SQL firewall for the loader script. Empty adds no rule.')
param clientIpAddress string = ''

@description('Health plan name shown on the page.')
param planName string = 'Lone Star Senior Health'

@description('Medicare Advantage contract number. H9999 is fictional.')
param contractNumber string = 'H9999'

@description('Year to publish. Empty publishes the previous calendar year.')
param reportingYear string = ''

@description('NCRONTAB schedule (UTC) for the daily metrics run.')
param metricsSchedule string = '0 0 7 * * *'

@description('Email for alerts. Empty creates the alerts without notifications.')
param alertEmail string = ''

@description('Seconds between availability checks from each test location. Standard tests are billed per run.')
@allowed([
  300
  600
  900
])
param availabilityTestFrequency int = 900

@description('Extra browser origins allowed to read the metrics file, such as a custom domain.')
param extraCorsOrigins array = []

@description('How long the upload SAS given to the Static Web Apps API stays valid (ISO 8601 duration).')
param uploadSasValidity string = 'P1Y'

@description('Days to keep loaded CSV files in the processed container.')
@minValue(1)
param processedRetentionDays int = 30

@description('Leave as is. Used to compute the upload SAS expiry.')
param deploymentTime string = utcNow('u')

param tags object = {
  course: 'MSITM-5350'
  project: 'Project-2'
  owner: 'Adedamola-Solanke'
  data: 'synthetic'
}

var prefix = toLower(namePrefix)
var suffix = take(uniqueString(resourceGroup().id), 6)
var names = {
  logAnalytics: 'log-${prefix}-${suffix}'
  appInsights: 'appi-${prefix}-${suffix}'
  publicStorage: 'st${replace(prefix, '-', '')}${suffix}'
  intakeStorage: 'st${replace(prefix, '-', '')}in${suffix}'
  sqlServer: 'sql-${prefix}-${suffix}'
  sqlDatabase: 'sqldb-pa-metrics'
  hostingPlan: 'asp-${prefix}-${suffix}'
  functionApp: 'func-${prefix}-${suffix}'
  staticWebApp: 'stapp-${prefix}-${suffix}'
}
var deploymentContainer = 'app-package'

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    location: location
    tags: tags
    workspaceName: names.logAnalytics
    appInsightsName: names.appInsights
  }
}

module staticWebApp 'modules/staticwebapp.bicep' = {
  name: 'static-web-app'
  params: {
    name: names.staticWebApp
    location: location
    tags: tags
  }
}

// Shared key access stays off here. This account holds the Functions host data,
// the deployment package and the public container that serves the totals.
module publicStorage 'modules/storage.bicep' = {
  name: 'storage-public'
  params: {
    name: names.publicStorage
    location: location
    tags: tags
    allowSharedKeyAccess: false
    allowBlobPublicAccess: true
    containers: [
      {
        name: 'public'
        publicAccess: 'Blob'
      }
      {
        name: deploymentContainer
        publicAccess: 'None'
      }
    ]
    corsOrigins: concat(['https://${staticWebApp.outputs.defaultHostname}'], extraCorsOrigins)
  }
}

// Shared key access is on only for this account, because the upload API on the
// Static Web Apps Free plan cannot use a managed identity. Nothing here is public.
module intakeStorage 'modules/storage.bicep' = {
  name: 'storage-intake'
  params: {
    name: names.intakeStorage
    location: location
    tags: tags
    allowSharedKeyAccess: true
    allowBlobPublicAccess: false
    containers: [
      {
        name: 'incoming'
        publicAccess: 'None'
      }
      {
        name: 'processed'
        publicAccess: 'None'
      }
    ]
    deletePrefixes: [
      'processed/'
    ]
    deleteAfterDays: processedRetentionDays
  }
}

module sql 'modules/sql.bicep' = {
  name: 'sql'
  params: {
    location: location
    tags: tags
    serverName: names.sqlServer
    databaseName: names.sqlDatabase
    adminLogin: sqlAdminLogin
    adminObjectId: sqlAdminObjectId
    adminPrincipalType: sqlAdminPrincipalType
    clientIpAddress: clientIpAddress
  }
}

module functionApp 'modules/functionapp.bicep' = {
  name: 'function-app'
  params: {
    location: location
    tags: tags
    hostingPlanName: names.hostingPlan
    functionAppName: names.functionApp
    publicStorageName: publicStorage.outputs.name
    intakeStorageName: intakeStorage.outputs.name
    deploymentContainerName: deploymentContainer
    appInsightsName: monitoring.outputs.appInsightsName
    sqlServerFqdn: sql.outputs.serverFqdn
    sqlDatabaseName: sql.outputs.databaseName
    planName: planName
    contractNumber: contractNumber
    reportingYear: reportingYear
    metricsSchedule: metricsSchedule
  }
}

module staticWebAppSettings 'modules/staticwebapp-settings.bicep' = {
  name: 'static-web-app-settings'
  params: {
    staticWebAppName: staticWebApp.outputs.name
    intakeStorageName: intakeStorage.outputs.name
    sasExpiry: dateTimeAdd(deploymentTime, uploadSasValidity, 'yyyy-MM-ddTHH:mm:ssZ')
  }
}

module alerts 'modules/alerts.bicep' = {
  name: 'alerts'
  params: {
    location: location
    tags: tags
    namePrefix: prefix
    appInsightsId: monitoring.outputs.appInsightsId
    sqlDatabaseId: sql.outputs.databaseId
    pageUrl: 'https://${staticWebApp.outputs.defaultHostname}/'
    metricsUrl: '${publicStorage.outputs.blobEndpoint}public/metrics.json'
    alertEmail: alertEmail
    testFrequency: availabilityTestFrequency
  }
}

output staticWebAppName string = staticWebApp.outputs.name
output siteUrl string = 'https://${staticWebApp.outputs.defaultHostname}'
output functionAppName string = functionApp.outputs.name
output functionAppPrincipalId string = functionApp.outputs.principalId
output metricsJsonUrl string = '${publicStorage.outputs.blobEndpoint}public/metrics.json'
output metricsCsvUrl string = '${publicStorage.outputs.blobEndpoint}public/metrics.csv'
output publicStorageAccount string = publicStorage.outputs.name
output intakeStorageAccount string = intakeStorage.outputs.name
output sqlServerFqdn string = sql.outputs.serverFqdn
output sqlDatabaseName string = sql.outputs.databaseName
output appInsightsName string = monitoring.outputs.appInsightsName
