const { spawnSync } = require('child_process');
const path = require('path');

function runPythonETL() {
  const scriptPath = path.join(__dirname, '..', 'python', 'etl.py');
  
  // Parse command-line arguments
  const args = process.argv.slice(2);
  const pythonArgs = [scriptPath];
  
  // Show help if requested
  if (args.includes('-h') || args.includes('--help')) {
    console.log(`
Node.js ETL Pipeline Wrapper
`);
    console.log('Usage: npm start [-- options]');
    console.log('       node src/run_etl.js [options]\n');
    console.log('Options:');
    console.log('  -f, --format <type>     Output format: text, csv, or json (default: text)');
    console.log('  -i, --input <file>      Input CSV file path');
    console.log('  -h, --help              Show this help\n');
    console.log('Examples:');
    console.log('  npm start');
    console.log('  npm start -- --format csv');
    console.log('  npm start -- -f json -i data/customers-2000000.csv');
    console.log('  node src/run_etl.js --format json\n');
    process.exit(0);
  }
  
  // Parse and validate format option
  let format = 'text';
  const formatIndex = args.findIndex(arg => arg === '-f' || arg === '--format');
  if (formatIndex !== -1 && args[formatIndex + 1]) {
    format = args[formatIndex + 1];
    if (!['text', 'csv', 'json'].includes(format)) {
      console.error(`Error: Invalid format '${format}'. Must be text, csv, or json.`);
      process.exit(1);
    }
    pythonArgs.push('--format', format);
  }
  
  // Parse input file option
  const inputIndex = args.findIndex(arg => arg === '-i' || arg === '--input');
  if (inputIndex !== -1 && args[inputIndex + 1]) {
    const inputFile = args[inputIndex + 1];
    pythonArgs.push('--input', inputFile);
  }
  
  console.log(`Running ETL with format: ${format}\n`);
  
  const result = spawnSync('python3', pythonArgs, { stdio: 'inherit' });

  if (result.error) {
    console.error('Failed to run Python ETL:', result.error);
    process.exit(1);
  }

  process.exit(result.status || 0);
}

runPythonETL();
