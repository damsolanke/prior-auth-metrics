// App settings for the Static Web Apps managed API. Managed functions on the
// Free plan cannot use a managed identity, so the upload API gets a SAS-based
// connection string instead of the account key. The SAS can only create new
// blobs in the incoming container, over HTTPS, until sasExpiry.

param staticWebAppName string
param intakeStorageName string
param incomingContainer string = 'incoming'

@description('UTC expiry for the upload SAS, ISO 8601.')
param sasExpiry string

resource staticSite 'Microsoft.Web/staticSites@2025-03-01' existing = {
  name: staticWebAppName
}

resource intakeStorage 'Microsoft.Storage/storageAccounts@2025-06-01' existing = {
  name: intakeStorageName
}

var sasProperties = {
  canonicalizedResource: '/blob/${intakeStorageName}/${incomingContainer}'
  signedResource: 'c'
  signedPermission: 'c'
  signedProtocol: 'https'
  signedExpiry: sasExpiry
  keyToSign: 'key1'
}
var uploadSas = intakeStorage.listServiceSas('2025-06-01', sasProperties).serviceSasToken

resource appSettings 'Microsoft.Web/staticSites/config@2025-03-01' = {
  parent: staticSite
  name: 'appsettings'
  properties: {
    INCOMING_CONTAINER: incomingContainer
    INCOMING_STORAGE_CONNECTION_STRING: 'BlobEndpoint=${intakeStorage.properties.primaryEndpoints.blob};SharedAccessSignature=${uploadSas}'
  }
}
