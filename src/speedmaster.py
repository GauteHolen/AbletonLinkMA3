


class SpeedMaster:
    """
    SpeedMaster class to manage beat synchronization and tempo adjustments.

    Attributes:
        multiplier (float): Multiplier for the tempo.
        BPM (int): Beats per minute.
        resync_beat (int): Beat count at which to resynchronize.
        resync_command (str): Command to send for resynchronization.
        adjust_command (str): Command to send for tempo adjustment.
        speed_master_number (int): Identifier for the speed master.
        beat_count (int): Current beat count.
    """

    multiplier = 1.0
    BPM = 120
    resync_beat = 8
    resync_command = "FastSync"
    adjust_command = "LearnSpeed"
    speed_master_number = 1
    beat_count = 0


    def __init__(self, multiplier=1.0, BPM=120, resync_beat=8, resync_command="FastSync", adjust_command="LearnSpeed", speed_master_number=1):
        self.beat_count = 0
        self.multiplier = multiplier
        self.BPM = BPM
        self.resync_beat = resync_beat
        self.resync_command = resync_command
        self.adjust_command = adjust_command
        self.speed_master_number = speed_master_number

    def update_BPM(self, new_BPM):
        self.BPM = new_BPM

    def update_multiplier(self, new_multiplier):
        self.multiplier = new_multiplier

    def resync(self):
        self.beat_count += 1
        if self.beat_count == 1:
            return f"{self.resync_command} Master 3.{self.speed_master_number}"
        elif self.beat_count >= self.resync_beat:
            self.beat_count = 0
        return False


    def beat(self):
        return f"{self.adjust_command} Master 3.{self.speed_master_number}"

    def reset_beat_count(self):
        self.beat_count = 0