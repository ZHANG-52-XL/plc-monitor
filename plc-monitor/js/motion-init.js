/* motion-init.js — 动效 vendor 初始化（ESM module，晚于 app.js 执行）
 *
 * 职责：
 *  1. 注册 <number-flow> 自定义元素（web component）
 *  2. 暴露 paper-shaders 的 ShaderMount / meshGradientFragmentShader
 *  3. 就绪后派发 vendor-ready 事件，app.js 据此接管数字渲染与品牌区背景
 *
 * 全部本地 vendor 文件（js/vendor/），随 Service Worker 预缓存，离线可用；
 * 任何 import 失败仅影响对应增强，主功能（监控/报警）不受影响。
 */
import '/js/vendor/number-flow.mjs';
import { ShaderMount } from '/js/vendor/paper/shader-mount.js';
import { meshGradientFragmentShader } from '/js/vendor/paper/shaders/mesh-gradient.js';

window.__nfReady = true;
window.__paper = { ShaderMount, meshGradientFragmentShader };
window.dispatchEvent(new Event('vendor-ready'));
