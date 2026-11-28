#!/usr/bin/env node
// skill 构建 CLI（tasks 8.1）：node scripts/build-skills.js [outDir]
import { buildSkills } from './build-skills-lib.js';

const outDir = process.argv[2];
const built = buildSkills(outDir ? { outDir } : {});
console.log(`score skill : ${built.score.skillDir} (rules ${built.score.rulesVersion})`);
console.log(`polish skill: ${built.polish.skillDir} (rules ${built.polish.rulesVersion})`);
