/*
 * CPU Usage Graph using Google Charts
*/

// Load Google Charts libraries
google.charts.load('current', {'packages':['line','corechart']});
google.charts.setOnLoadCallback(drawCpuUsageChart);
google.charts.setOnLoadCallback(drawIOPsChart);
google.charts.setOnLoadCallback(drawThroughPutChart);

let cpuUsageChart
let cpuUsageData;
let cpuUsageOptions;
let cpuUsageDatarows = [];

DEFAULT_INTERVAL = 30 * 1000; // 30 seconds

async function drawCpuUsageChart() {
    // Initialize DataTable
    cpuUsageData = new google.visualization.DataTable();
    cpuUsageData.addColumn('string', 'Time');
    cpuUsageData.addColumn('number', '%User');
    cpuUsageData.addColumn('number', '%System');
    cpuUsageData.addColumn('number', 'IO Wait');
    cpuUsageOptions = {
        title: 'CPU Utilization',
        chartArea: { width: '85%', height: '70%' },
        hAxis: { title: 'Time', textStyle: { fontSize: 8 }, viewWindow: { min: 0 } },
        vAxis: { title: 'Percentage', viewWindow: { min: 0 } },
        legend: { position: 'bottom'},
        showPoints: true,
        tooltip: {isHtml: true},
        colors: ['#3366CC', '#DC3912', '#109618']
    };
    cpuUsageChart = new google.visualization.LineChart(document.getElementById('cpuUsage'));
    async function updateCpuUsageChart() {
        try {
            const response = await fetch('/api/cpu_usage');
            const data = await response.json();
            cpuUsageData.removeRows(0, cpuUsageData.getNumberOfRows());
            data.forEach(row => {
                cpuUsageData.addRow([row.time, row.user, row.system, row.iowait_idle]);
            });
            if (data.length > 10){
                cpuUsageData.removeRows(0, data.length - 12);
            }
            cpuUsageChart.draw(cpuUsageData, cpuUsageOptions);
        } catch (error) {
            console.error('Error fetching CPU usage data:', error);
        }
    }
    updateCpuUsageChart();
    setInterval(updateCpuUsageChart, 60 * 1000); // Update every 1 minute
}
let iopsChart;
let iopsData;
let iopsOptions;
let iopsDatarows = [];
let interval = DEFAULT_INTERVAL;
let num_entries = 0; // size of server side history

async function drawIOPsChart() {
    // Initialize DataTable
    iopsData = new google.visualization.DataTable();
    iopsData.addColumn('string', 'Time');
    iopsData.addColumn('number', 'Read');
    iopsData.addColumn('number', 'Write');
    iopsOptions = {
        title: 'IOPS',
        chartArea: { width: '85%', height: '65%' },
        hAxis: { title: 'Time', textStyle: { fontSize: 8 }, viewWindow: { min: 0 } },
        vAxis: { viewWindow: { min: 0 } },
        legend: { position: 'bottom' },
        showPoints: true,
        colors: ['#DC3912', '#109618']
    }
    iopsChart = new google.visualization.LineChart(document.getElementById('totalIOPs'));
    async function updateIOPsChart() {
        try {
            const response = await fetch('/api/disk_io/2');
            const data = await response.json();
            iopsData.removeRows(0, iopsData.getNumberOfRows());
            data.forEach(row => {
                num_entries = row.num_entries;
                iopsData.addRow([row.time, row.read_iops, row.write_iops]);
            });
            if (data.length > 12){
                iopsData.removeRows(0, data.length - 12);
            }
            iopsChart.draw(iopsData, iopsOptions);
        } catch (error) {
            console.error('Error fetching IOPS data:', error);
        }
    }   
    updateIOPsChart();

    setInterval(updateIOPsChart, DEFAULT_INTERVAL); 
}
let throughputChart;
let throughputData;
let throughputOptions;
let throughputDatarows = [];

async function drawThroughPutChart() {
    // Initialize DataTable
    throughputData = new google.visualization.DataTable();
    throughputData.addColumn('string', 'Time');
    throughputData.addColumn('number', 'Read');
    throughputData.addColumn('number', 'Write');
    throughputOptions = {
        title: 'Throughput',
        chartArea: { width: '85%', height: '65%' },
        hAxis: { title: 'Time', textStyle: { fontSize: 8 }, viewWindow: { min: 0 } },
        vAxis: { title: 'MBytes/Sec', viewWindow: { min: 0 } },
        legend: { position: 'bottom' },
        showPoints: true,
        colors: ['#DC3912', '#109618']
    }
    throughputChart = new google.visualization.LineChart(document.getElementById('ReadWriteThroughPut'));
    async function updateThroughPutChart() {
        try {
            const response = await fetch('/api/disk_io/2');
            const data = await response.json();
            throughputData.removeRows(0, throughputData.getNumberOfRows());
            data.forEach(row => {
                num_entries = row.num_entries;
                throughputData.addRow([row.time, row.read_throughput, row.write_throughput]);
            });
            if (data.length > 12){
                throughputData.removeRows(0, data.length - 12);
            }
            throughputChart.draw(throughputData, throughputOptions);
        } catch (error) {
            console.error('Error fetching Throughput data:', error);
        }
    }   
    updateThroughPutChart();

    setInterval(updateThroughPutChart, DEFAULT_INTERVAL); 
}
