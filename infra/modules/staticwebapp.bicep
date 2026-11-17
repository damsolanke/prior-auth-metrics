param name string

@description('Static Web Apps regions: westus2, centralus, eastus2, westeurope, eastasia.')
param location string

param tags object

resource staticSite 'Microsoft.Web/staticSites@2025-03-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: 'Free'
    tier: 'Free'
  }
  properties: {
    allowConfigFileUpdates: true
    stagingEnvironmentPolicy: 'Enabled'
  }
}

output name string = staticSite.name
output id string = staticSite.id
output defaultHostname string = staticSite.properties.defaultHostname
