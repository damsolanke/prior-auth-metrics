// Application Insights watching the public page, the published data file and
// the scheduled job, plus a warning before the free SQL allowance runs out.

param location string
param tags object
param namePrefix string
param appInsightsId string
param sqlDatabaseId string

@description('Public page URL, checked from three US locations.')
param pageUrl string

@description('Published metrics.json URL.')
param metricsUrl string

@description('Email for notifications. Empty creates the alerts without anyone to notify.')
param alertEmail string = ''

@description('Seconds between availability checks from each location (300, 600 or 900).')
@allowed([
  300
  600
  900
])
param testFrequency int = 900

var notify = !empty(alertEmail)
var actionGroupName = 'ag-${namePrefix}'
var actionGroupIds = notify ? [resourceId('Microsoft.Insights/actionGroups', actionGroupName)] : []
var metricAlertActions = [for id in actionGroupIds: { actionGroupId: id }]

// South Central US, North Central US and East US.
var testLocations = [
  { Id: 'us-tx-sn1-azr' }
  { Id: 'us-il-ch1-azr' }
  { Id: 'us-va-ash-azr' }
]
var linkTag = {
  'hidden-link:${appInsightsId}': 'Resource'
}

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = if (notify) {
  name: actionGroupName
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'pa-metrics'
    enabled: true
    emailReceivers: [
      {
        name: 'site-owner'
        emailAddress: alertEmail
        useCommonAlertSchema: true
      }
    ]
  }
}

resource pageTest 'Microsoft.Insights/webtests@2022-06-15' = {
  name: 'avail-page-${namePrefix}'
  location: location
  tags: union(tags, linkTag)
  kind: 'standard'
  properties: {
    SyntheticMonitorId: 'avail-page-${namePrefix}'
    Name: 'Public metrics page'
    Description: 'Loads the public page and looks for its heading.'
    Enabled: true
    Frequency: testFrequency
    Timeout: 30
    Kind: 'standard'
    RetryEnabled: true
    Locations: testLocations
    Request: {
      RequestUrl: pageUrl
      HttpVerb: 'GET'
      ParseDependentRequests: false
    }
    ValidationRules: {
      ExpectedHttpStatusCode: 200
      SSLCheck: true
      SSLCertRemainingLifetimeCheck: 7
      ContentValidation: {
        ContentMatch: 'Prior authorization metrics'
        IgnoreCase: true
        PassIfTextFound: true
      }
    }
  }
}

resource dataTest 'Microsoft.Insights/webtests@2022-06-15' = {
  name: 'avail-data-${namePrefix}'
  location: location
  tags: union(tags, linkTag)
  kind: 'standard'
  properties: {
    SyntheticMonitorId: 'avail-data-${namePrefix}'
    Name: 'Published metrics.json'
    Description: 'Fetches the published data file the page reads.'
    Enabled: true
    Frequency: testFrequency
    Timeout: 30
    Kind: 'standard'
    RetryEnabled: true
    Locations: testLocations
    Request: {
      RequestUrl: metricsUrl
      HttpVerb: 'GET'
      ParseDependentRequests: false
    }
    ValidationRules: {
      ExpectedHttpStatusCode: 200
      SSLCheck: true
      SSLCertRemainingLifetimeCheck: 7
      ContentValidation: {
        ContentMatch: 'reporting_year'
        IgnoreCase: false
        PassIfTextFound: true
      }
    }
  }
}

resource pageAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-page-${namePrefix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'The public page failed its availability test from at least two locations.'
    severity: 1
    enabled: true
    scopes: [
      pageTest.id
      appInsightsId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.WebtestLocationAvailabilityCriteria'
      webTestId: pageTest.id
      componentId: appInsightsId
      failedLocationCount: 2
    }
    actions: metricAlertActions
  }
  dependsOn: [
    actionGroup
  ]
}

resource dataAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-data-${namePrefix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'The published metrics.json failed its availability test from at least two locations.'
    severity: 1
    enabled: true
    scopes: [
      dataTest.id
      appInsightsId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.WebtestLocationAvailabilityCriteria'
      webTestId: dataTest.id
      componentId: appInsightsId
      failedLocationCount: 2
    }
    actions: metricAlertActions
  }
  dependsOn: [
    actionGroup
  ]
}

// The job logs PA_METRICS_PUBLISHED after each successful publish. No such line
// in 26 hours means the daily run failed or never started.
resource jobAlert 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = {
  name: 'alert-job-${namePrefix}'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'Metrics job has not published in 26 hours'
    description: 'No successful run of the scheduled metrics job in the last 26 hours.'
    severity: 2
    enabled: true
    scopes: [
      appInsightsId
    ]
    evaluationFrequency: 'PT1H'
    windowSize: 'P2D'
    criteria: {
      allOf: [
        {
          query: 'traces | where timestamp > ago(26h) | where message startswith "PA_METRICS_PUBLISHED"'
          timeAggregation: 'Count'
          operator: 'LessThan'
          threshold: 1
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    autoMitigate: true
    actions: {
      actionGroups: actionGroupIds
    }
  }
  dependsOn: [
    actionGroup
  ]
}

resource freeAllowanceAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-sql-free-${namePrefix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'Less than 10 percent of this month\'s free SQL vCore seconds remain. The database pauses when they run out.'
    severity: 2
    enabled: true
    scopes: [
      sqlDatabaseId
    ]
    evaluationFrequency: 'PT1H'
    windowSize: 'PT1H'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'FreeAmountRemaining'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'Microsoft.Sql/servers/databases'
          metricName: 'free_amount_remaining'
          operator: 'LessThan'
          threshold: 10000
          timeAggregation: 'Minimum'
        }
      ]
    }
    actions: metricAlertActions
  }
  dependsOn: [
    actionGroup
  ]
}
