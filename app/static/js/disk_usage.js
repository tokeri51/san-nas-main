/*
    Disk usage pie chart using Google graphs
    Disk IOPs line chart using Google graphs
        Read IOPS and Write IOPS line chart using Google graphs
    Disk Throughput line chart using Google graphs
        Read Megabytes/sec and Write Megabytes/sec line chart using Google graphs
*/

// Load Google Charts libraries
google.charts.load('current', {'packages':['corechart']});
google.charts.setOnLoadCallback(drawPieChart);
google.charts.setOnLoadCallback(drawIOPsChart);
google.charts.setOnLoadCallback(drawThroughPutChart);

function handleComboBoxEvent(selectedValue) {
    if (!selectedValue) {
        selectedValue = '/';
    }
    drawPieChart(selectedValue);
}

function drawPieChart(selectedValue) {
    // Fetch data from FastAPI endpoint
       if (selectedValue === undefined || selectedValue === null || selectedValue === "") {
        selectedValue = 0;
    }
    
    fetch('/api/disk_usage/' + encodeURI(selectedValue))
        .then(response => response.json())
        .then(data => {
            // Create DataTable
            var chartData = google.visualization.arrayToDataTable(data);

            // Chart options
            var options = {
                title: 'Volume Capacity',
                chartArea: { width: '85%', height: '70%' },
                is3D: true, // Set to true for 3D pie
                legend: { position: 'bottom', alignment: 'center' },
                slices: {
                    0: { offset: 0.2, color: '#DC3912' },  // Offset the first slice and color brown (Used)
                    1: { color: '#109618' }   // color green second slice (Free)
                },
                titleTextStyle: {
                    fontSize: 16,
                    bold: true
                }
            };

            // Instantiate and draw our chart, passing in data and options.
            var chart = new google.visualization.PieChart(document.getElementById('diskUsage'));
            chart.draw(chartData, options);
        })
        .catch(error => console.error('Error fetching data:', error));
}

DEFAULT_INTERVAL = 30 * 1000; // 30 seconds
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
        title: 'Total IOPS',
        chartArea: { width: '85%', height: '60%' },
        hAxis: { title: 'Time', textStyle: { fontSize: 8 }, viewWindow: { min: 0 } },
        vAxis: { viewWindow: { min: 0 } },
        legend: { position: 'bottom' },
        showPoints: true,
        colors: ['#DC3912', '#109618']
    }
    iopsChart = new google.visualization.LineChart(document.getElementById('totalIOPs'));
    async function updateIOPsChart() {
        try {
            const response = await fetch('/api/disk_io/1');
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
    /*
     * adjust interval according to:
     * first 12 times = every 30 seconds
     * next 5 times = every minute
     * after that every 30 minutes
     */
    if (num_entries <= 12) {
        interval = DEFAULT_INTERVAL;
    } else if (num_entries <= 17) {
        interval = 60 * 1000; // 1 minute
    } else {
        interval = 30 * 60 * 1000; // 30 minutes
    }

    setInterval(updateIOPsChart, interval); 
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
        title: 'Total Throughput',
        chartArea: { width: '85%', height: '65%' },
        hAxis: { title: 'Time', textStyle: { fontSize: 8 }, viewWindow: { min: 0 } },
        vAxis: { title: 'MBytes/Sec', minValue: 0, viewWindow: { min: 0 }},
        legend: { position: 'bottom' },
        showPoints: true,
        colors: ['#DC3912', '#109618']
    }
    throughputChart = new google.visualization.LineChart(document.getElementById('totalThrouPut'));
    async function updateThroughPutChart() {
        try {
            const response = await fetch('/api/disk_io/1');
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
    /*
     * adjust interval according to:
     * first 12 times = every 30 seconds
     * next 5 times = every minute
     * after that every 30 minutes
     */
    if (num_entries <= 12) {
        interval = DEFAULT_INTERVAL;
    } else if (num_entries <= 17) {
        interval = 60 * 1000; // 1 minute
    } else {
        interval = 30 * 60 * 1000; // 30 minutes
    }

    setInterval(updateThroughPutChart, interval); 
}

