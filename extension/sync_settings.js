// Shared preference schema. Loading this file never reads browser sessions.
globalThis.CredentialSync = (() => {
  const services = Object.freeze({
    roblox: {name: 'Roblox', origins: ['https://*.roblox.com/*']},
    rolimons: {name: 'Rolimons', origins: ['https://*.rolimons.com/*']},
    routility: {name: 'RoUtility', origins: ['https://routility.io/*']},
    adurite: {name: 'Adurite', origins: ['https://*.adurite.com/*']},
  });
  function normalize(raw) {
    const valid = raw?.version === 1 && typeof raw.revision === 'string' && raw.revision.length > 0;
    return {
      version: 1,
      revision: valid && typeof raw.revision === 'string' ? raw.revision : '',
      automatic: valid && raw.automatic === true,
      services: Object.fromEntries(Object.keys(services).map(key => [key, valid && raw.services?.[key] === true])),
    };
  }
  function selected(settings) {
    return Object.keys(services).filter(key => settings.services[key]);
  }
  return Object.freeze({services, normalize, selected});
})();
