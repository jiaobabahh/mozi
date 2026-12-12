import {developmentBridge,lifecycle} from './services/runtime';
App({moziDevelopment:developmentBridge,onShow(){lifecycle.set(true)},onHide(){lifecycle.set(false)}});
