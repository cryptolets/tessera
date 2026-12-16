#ifndef TB_HELPER_H
#define TB_HELPER_H

#include <iostream>
#include <vector>
#include <assert.h>
#include <fstream>
#include <mc_scverify.h>
#include <string>
#include <ac_int.h>
#include "csvparser.h"
using namespace std;

typedef vector<vector<string>> csv_t;

template<int W>
ac_int<W, false> parse_ac_int(const std::string &str) {
    ac_int<W, false> v = 0;
    for (char c : str) {
        if (c < '0' || c > '9') break; // stop at first non-digit
        v *= 10;
        v += (c - '0');
    }
    return v;
}

void run_tb(
    vector<string> (*run_per_row)(vector<string>& samples_row),
    string samples_file,
    string output_file
);

// Streaming mode: column 0 of each row is a test id, and the rows of one test are
// next to each other. run_per_test gets a test's rows without the id and returns
// any number of output rows; the id is put back in front of each.
void run_tb_stream(
    csv_t (*run_per_test)(csv_t& test_rows),
    string samples_file,
    string output_file
);

// The next row of goldens.csv, beside the samples, for a stub that replays it
vector<string> next_golden_row();

int ReadCSV_Samples(string filename, csv_t &samples);
bool WriteCSV_Samples(string oFileName, csv_t &samples);

#endif // TB_HELPER_H