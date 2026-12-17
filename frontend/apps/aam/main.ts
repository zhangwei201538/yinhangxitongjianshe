import { mountSubsystemApp } from '@/appBootstrap'
import App from './App.vue'
import router from './router'

void mountSubsystemApp({
  rootComponent: App,
  router,
  isAam: true,
})
