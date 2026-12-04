'''
Class and functions for handling SMuRF data input and output.
Adapted from simonsobs/sotodlib/sotodlib/io/load_smurf.py
'''

import numpy as np
import yaml
import ast
import re
from spt3g import core as spt3g_core


class SmurfStatus:
    """
    This is a class that attempts to extract essential information from the
    SMuRF status dictionary so it is more easily accessible. If the necessary
    information for an attribute is not present in the dictionary, the
    attribute will be set to None.


    Attributes
    ------------
        status : dict
            Full smurf status dictionary
        num_chans: int
            Number of channels that are streaming
        mask : Optional[np.ndarray]
            Array with length ``num_chans`` that describes the mapping
            of readout channel to absolute smurf channel.
        mask_inv : np.ndarray
            Array with dimensions (NUM_BANDS, CHANS_PER_BAND) where
            ``mask_inv[band, chan]`` tells you the readout channel for a given
            band, channel combination.
        freq_map : Optional[np.ndarray]
            An array of size (NUM_BANDS, CHANS_PER_BAND) that has the mapping
            from (band, channel) to resonator frequency. If the mapping is not
            present in the status dict, the array will full of np.nan.
        filter_a : Optional[np.ndarray]
            The A parameter of the readout filter.
        filter_b : Optional[np.ndarray]
            The B parameter of the readout filter.
        filter_gain : Optional[float]
            The gain of the readout filter.
        filter_order : Optional[int]
            The order of the readout filter.
        filter_enabled : Optional[bool]
            True if the readout filter is enabled.
        downsample_factor : Optional[int]
            Downsampling factor
        downsample_enabled : Optional[bool]
            Whether downsampler is enabled
        flux_ramp_rate_hz : float
            Flux Ramp Rate calculated from the RampMaxCnt and the digitizer
            frequency.
    """

    NUM_BANDS = 8
    CHANS_PER_BAND = 512

    def __init__(self):
        self.status = None

    def __call__(self, frame):
        if not (
            (frame.type == spt3g_core.G3FrameType.Wiring) &
             (frame.get('dump') == 1)
        ):
            return

        self.status = yaml.load(frame["status"], Loader=yaml.CSafeLoader)

        self.start = frame["time"].time / spt3g_core.G3Units.s
        self.stop = frame["time"].time / spt3g_core.G3Units.s
        self.stream_id = frame.get("sostream_id")
        self.session_id = frame.get("session_id")
        self.stream_version = frame.get("sostream_version")

        # Reads in useful status values as attributes
        mapper_root = "AMCc.SmurfProcessor.ChannelMapper"
        self.num_chans = self.status.get(f"{mapper_root}.NumChannels")

        # Tries to set values based on expected rogue tree
        self.mask = self.status.get(f"{mapper_root}.Mask")
        self.mask_inv = np.full((self.NUM_BANDS, self.CHANS_PER_BAND), -1)
        if self.mask is not None:
            self.mask = np.array(ast.literal_eval(self.mask))

            # Creates inverse mapping
            for i, chan in enumerate(self.mask):
                b = chan // self.CHANS_PER_BAND
                c = chan % self.CHANS_PER_BAND
                self.mask_inv[b, c] = i

        tune_root = "AMCc.FpgaTopLevel.AppTop.AppCore.SysgenCryo.tuneFilePath"
        self.tune = self.status.get(tune_root)
        if self.tune is not None and len(self.tune) > 0:
            self.tune = self.tune.split("/")[-1]

        pysmurf_root = "AMCc.SmurfProcessor.SOStream"
        self.action = self.status.get(f"{pysmurf_root}.pysmurf_action")
        if self.action == "":
            self.action = None
        self.action_timestamp = self.status.get(
            f"{pysmurf_root}.pysmurf_action_timestamp"
        )
        if self.action_timestamp == 0:
            self.action_timestamp = None

        filter_root = "AMCc.SmurfProcessor.Filter"
        self.filter_a = self.status.get(f"{filter_root}.A")
        if self.filter_a is not None:
            self.filter_a = np.array(ast.literal_eval(self.filter_a))
        self.filter_b = self.status.get(f"{filter_root}.B")
        if self.filter_b is not None:
            self.filter_b = np.array(ast.literal_eval(self.filter_b))
        self.filter_gain = self.status.get(f"{filter_root}.Gain")
        self.filter_order = self.status.get(f"{filter_root}.Order")
        self.filter_enabled = not self.status.get(f"{filter_root}.Disable")

        ds_root = "AMCc.SmurfProcessor.Downsampler"
        self.downsample_factor = self.status.get(f"{ds_root}.Factor")
        self.downsample_enabled = not self.status.get(f"{ds_root}.Disable")

        ds_mode = self.status.get(f"{ds_root}.DownsamplerMode", "Internal")
        self.downsample_external = ds_mode.lower() == 'external'

        # Tries to make resonator frequency map
        self.freq_map = np.full((self.NUM_BANDS, self.CHANS_PER_BAND), np.nan)
        band_roots = [
            f"AMCc.FpgaTopLevel.AppTop.AppCore.SysgenCryo.Base[{band}]"
            for band in range(self.NUM_BANDS)
        ]
        for band in range(self.NUM_BANDS):
            band_root = band_roots[band]
            band_center = self.status.get(f"{band_root}.bandCenterMHz")
            subband_offset = self.status.get(f"{band_root}.toneFrequencyOffsetMHz")
            channel_offset = self.status.get(
                f"{band_root}.CryoChannels.centerFrequencyArray"
            )

            # Skip band if one of these fields is None
            if None in [band_center, subband_offset, channel_offset]:
                continue

            subband_offset = np.array(ast.literal_eval(subband_offset))
            channel_offset = np.array(ast.literal_eval(channel_offset))
            self.freq_map[band] = band_center + subband_offset + channel_offset

        # Calculates flux ramp reset rate (Pulled from pysmurf's code)
        rtm_root = "AMCc.FpgaTopLevel.AppTop.AppCore.RtmCryoDet"
        ramp_max_cnt = self.status.get(f"{rtm_root}.RampMaxCnt")
        if ramp_max_cnt is None:
            self.flux_ramp_rate_hz = None
        else:
            digitizer_freq_mhz = float(
                self.status.get(f"{band_roots[0]}.digitizerFrequencyMHz", 614.4)
            )
            ramp_max_cnt_rate_hz = 1.0e6 * digitizer_freq_mhz / 2.0
            self.flux_ramp_rate_hz = ramp_max_cnt_rate_hz / (ramp_max_cnt + 1)
        self._make_tags()

    def _make_tags(self, delimiters=",|\\t| "):
        """Build list of tags from SMuRF status"""
        tags = self.status.get("AMCc.SmurfProcessor.SOStream.stream_tag")
        if tags is None:
            self.tags = []
            return
        self.tags = re.split(delimiters, tags)
        if len(self.tags) == 1 and self.tags[0] == "":
            self.tags = []

    @classmethod
    def from_file(cls, filename):
        """Generates a Smurf Status from a .g3 file.

        Args
        ----
            filename : str or list
        """
        if isinstance(filename, str):
            filenames = [filename]
        else:
            filenames = filename
        status = cls()
        pipe = spt3g_core.G3Pipeline()
        pipe.Add(spt3g_core.G3Reader, filename=filenames)
        pipe.Add(status)
        pipe.Run()
        return status

    def readout_to_smurf(self, rchan):
        """
        Converts from a readout channel number to (band, channel).

        Args
        -----
            rchans : int or List[int]
                Readout channel to convert. If a list or array is passed,
                this will return an array of bands and array of smurf channels.

        Returns
        --------
            band, channel : (int, int) or (List[int], List[int])
                The band, channel combination that is has readout channel
                ``rchan``.
        """
        abs_smurf_chan = self.mask[rchan]
        return (
            abs_smurf_chan // self.CHANS_PER_BAND,
            abs_smurf_chan % self.CHANS_PER_BAND,
        )

    def smurf_to_readout(self, band, chan):
        """
        Converts from (band, channel) to a readout channel number.
        If the channel is not streaming, returns -1.

        Args:
            band : int, List[int]
                The band number, or list of band numbers corresopnding to
                channel input array.
            chan : int, List[int]
                Channel number or list of channel numbers.
        """
        return self.mask_inv[band, chan]


def get_channel_info(status, mask=None):
    """Generate baseline channel map from status object"""
    ch_list = np.arange(status.num_chans)
    if mask is not None:
        ch_list = ch_list[mask]

    ch_info = np.zeros(
        len(ch_list),
        dtype=[
            ("idx", int),
            ("rchannel", np.str_, 30),
            ("band", int),
            ("channel", int),
            ("freqs", float),
        ],
    )
    ch_info["idx"] = ch_list

    for i, ch in enumerate(ch_info["idx"]):
        try:
            sch = status.readout_to_smurf(ch)
            ch_info[i]["rchannel"] = "r{:04d}".format(ch)
            ch_info[i]["freqs"] = status.freq_map[sch[0], sch[1]]
            ch_info[i]["band"] = sch[0]
            ch_info[i]["channel"] = sch[1]
        except:
            ch_info[i]["rchannel"] = "r{:04d}".format(ch)
            ch_info[i]["freqs"] = -1
            ch_info[i]["band"] = -1
            ch_info[i]["channel"] = -1

    return ch_info


class SmurfTOD(object):

    RAD_PER_COUNT = np.pi / 2**15

    def __init__(self):
        self.data = None
        self.primary = None
        self.tes_biases = None

    def __call__(self, frame):
        if frame.type == spt3g_core.G3FrameType.Scan:
            self.slow_primary = frame.get("slow_primary")
            self.stream_version = frame.get("sostream_version")
            self.stream_id = frame.get("sostream_id")
            self.session_id = frame.get("session_id")
    
            if self.data is None:
                self.data = frame["data"]
                self.primary = frame["primary"]
                self.tes_biases = frame["tes_biases"]
            else:
                self.data = self.data.concatenate([self.data, frame["data"]])
                self.primary = self.primary.concatenate(
                    [self.primary, frame["primary"]]
                )
                self.tes_biases = self.tes_biases.concatenate(
                    [self.tes_biases, frame["tes_biases"]]
                )

        elif frame.type == spt3g_core.G3FrameType.EndProcessing:            
            # Convert G3 data types to numpy
            self.timestamps = np.asarray(self.data.times) / spt3g_core.G3Units.s
            self.data = self.data.data
            self.tes_biases = self.tes_biases.data
            self.primary = np.rec.fromarrays(self.primary.data, names=self.primary.names)
            self.slow_primary = dict(self.slow_primary)

    def convert_to_phase(self):
        """Replace `data` in DAC counts with `signal` in SQUID phase.
        This matches the sotodlib AxisManager units.
        """
        if hasattr(self, 'data'):
            setattr(self, 'signal', getattr(self, 'data'))
            delattr(self, 'data')
            self.signal = self.signal * self.RAD_PER_COUNT

    def convert_to_dac(self):
        """Replace `signal` in in SQUID phase with `data` in DAC counts.
        """
        if hasattr(self, 'signal'):
            setattr(self, 'data', getattr(self, 'signal'))
            delattr(self, 'signal')
            self.signal = self.signal/self.RAD_PER_COUNT


def load_smurf(filename):
    """Load SMuRF data from a g3 file(s)"""

    if isinstance(filename, str):
        filenames = [filename]
    else:
        filenames = filename
    status = SmurfStatus()
    tod = SmurfTOD()
    pipe = spt3g_core.G3Pipeline()
    pipe.Add(spt3g_core.G3Reader, filename = filenames)
    # Grab and parse Smurf status from Wiring frame
    pipe.Add(status)
    # Accumulate all scan frames
    pipe.Add(tod)
    pipe.Run()

    tod.convert_to_phase()
    ch_info = get_channel_info(status)
    tod.ch_info = ch_info.view(np.recarray)
    
    return tod
