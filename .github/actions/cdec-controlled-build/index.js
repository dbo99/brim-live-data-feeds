const path = require('node:path');
const { spawnSync } = require('node:child_process');

const root = process.env.GITHUB_WORKSPACE;
const command = path.join(root, 'scripts', 'cdec_live_jobs.py');
const env = {
  ...process.env,
  CDEC_NODE: process.execPath,
  CDEC_UPLOADER: path.join(root, '.cdec-uploader', 'dist', 'upload', 'index.js')
};
const result = spawnSync('/usr/bin/python3', ['-B', command, 'build'], {env, stdio: 'inherit'});
process.exitCode = Number.isInteger(result.status) ? result.status : 1;
