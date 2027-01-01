using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;

namespace Lhre.Beam
{
    /// <summary>A QR code for a short web address (ISO/IEC 18004: bytes, error correction M, versions 1 to 6).
    /// From version 7 on, a code needs more marks. 106 bytes are enough for an address.</summary>
    public static class Qr
    {
        // For each version: data bytes, blocks, correction bytes of a block.
        static readonly int[][] Sizes =
        {
            new[] { 16, 1, 10 }, new[] { 28, 1, 16 }, new[] { 44, 1, 26 }, new[] { 64, 2, 18 }, new[] { 86, 2, 24 }, new[] { 108, 4, 16 }
        };

        /// <summary>The code: true is dark. Without the white edge of 4 that each reader needs.</summary>
        public static bool[,] Make(string text)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(text);
            int version = Array.FindIndex(Sizes, s => s[0] >= bytes.Length + 2) + 1;
            if (version == 0) throw new ArgumentException("the address is too long for the QR code: " + text);
            byte[] all = Interleave(Data(bytes, Sizes[version - 1][0]), Sizes[version - 1]);

            bool[,] best = null;
            int least = int.MaxValue;
            for (int mask = 0; mask < 8; mask++)
            {
                bool[,] code = Draw(version, all, mask);
                int penalty = Penalty(code);
                if (penalty >= least) continue;
                least = penalty;
                best = code;
            }
            return best;
        }

        static byte[] Data(byte[] text, int length)
        {
            // Mode 4 (bytes) in 4 bits, the length in 8 bits, the text, then 4 zero bits: all shifted by half a byte.
            var data = new List<byte> { (byte)(0x40 | text.Length >> 4) };
            byte last = (byte)text.Length;
            foreach (byte b in text)
            {
                data.Add((byte)(last << 4 | b >> 4));
                last = b;
            }
            data.Add((byte)(last << 4));
            for (byte fill = 0xEC; data.Count < length; fill ^= 0xEC ^ 0x11) data.Add(fill);
            return data.ToArray();
        }

        static byte[] Interleave(byte[] data, int[] size)
        {
            int blocks = size[1], each = size[0] / blocks;
            var parts = Enumerable.Range(0, blocks).Select(b => data.Skip(b * each).Take(each).ToArray()).ToList();
            var checks = parts.Select(p => Correction(p, size[2])).ToList();
            var all = new List<byte>();
            for (int i = 0; i < each; i++) all.AddRange(parts.Select(p => p[i]));
            for (int i = 0; i < size[2]; i++) all.AddRange(checks.Select(c => c[i]));
            return all.ToArray();
        }

        static byte Times(byte a, byte b)
        {
            int product = 0;
            for (int bit = 7; bit >= 0; bit--)
            {
                product = product << 1 ^ (product >> 7) * 0x11D;
                product ^= (b >> bit & 1) * a;
            }
            return (byte)product;
        }

        /// <summary>Reed-Solomon: the rest of the data divided by (x-1)(x-2)(x-4)...</summary>
        static byte[] Correction(byte[] data, int length)
        {
            var divisor = new byte[length];
            divisor[length - 1] = 1;
            byte root = 1;
            for (int i = 0; i < length; i++, root = Times(root, 2))
                for (int j = 0; j < length; j++)
                    divisor[j] = (byte)(Times(divisor[j], root) ^ (j + 1 < length ? divisor[j + 1] : 0));
            var rest = new byte[length];
            foreach (byte b in data)
            {
                byte factor = (byte)(b ^ rest[0]);
                Array.Copy(rest, 1, rest, 0, length - 1);
                rest[length - 1] = 0;
                for (int j = 0; j < length; j++) rest[j] ^= Times(divisor[j], factor);
            }
            return rest;
        }

        static bool[,] Draw(int version, byte[] all, int mask)
        {
            int size = version * 4 + 17;
            var code = new bool[size, size]; // row, column
            var used = new bool[size, size];
            Action<int, int, bool> set = (row, column, dark) => { code[row, column] = dark; used[row, column] = true; };

            for (int i = 0; i < size; i++)
            {
                set(6, i, i % 2 == 0);
                set(i, 6, i % 2 == 0);
            }
            foreach (int[] corner in new[] { new[] { 3, 3 }, new[] { 3, size - 4 }, new[] { size - 4, 3 } })
                for (int r = -4; r <= 4; r++)
                    for (int c = -4; c <= 4; c++)
                    {
                        int row = corner[0] + r, column = corner[1] + c, ring = Math.Max(Math.Abs(r), Math.Abs(c));
                        if (row >= 0 && row < size && column >= 0 && column < size) set(row, column, ring != 2 && ring != 4);
                    }
            if (version > 1)
                for (int r = -2; r <= 2; r++)
                    for (int c = -2; c <= 2; c++)
                        set(size - 7 + r, size - 7 + c, Math.Max(Math.Abs(r), Math.Abs(c)) != 1);

            // 15 bits say "correction M" and the mask, two times.
            int format = mask;
            for (int i = 0; i < 10; i++) format = format << 1 ^ (format >> 9) * 0x537;
            format = (mask << 10 | format) ^ 0x5412;
            for (int i = 0; i < 15; i++)
            {
                bool dark = (format >> i & 1) != 0;
                set(i < 6 ? i : i < 8 ? i + 1 : size - 15 + i, 8, dark);
                set(8, i < 8 ? size - 1 - i : i == 8 ? 7 : 14 - i, dark);
            }
            set(size - 8, 8, true);

            // The data goes up and down in strips of two columns, from the right.
            int bitAt = 0;
            bool up = true;
            for (int right = size - 1; right > 0; right -= 2, up = !up)
            {
                if (right == 6) right--;
                for (int i = 0; i < size; i++)
                    for (int column = right; column > right - 2; column--)
                    {
                        int row = up ? size - 1 - i : i;
                        if (used[row, column]) continue;
                        bool dark = bitAt < all.Length * 8 && (all[bitAt / 8] >> (7 - bitAt % 8) & 1) != 0;
                        bitAt++;
                        code[row, column] = dark ^ Masked(mask, row, column);
                    }
            }
            return code;
        }

        static bool Masked(int mask, int y, int x)
        {
            switch (mask)
            {
                case 0: return (x + y) % 2 == 0;
                case 1: return y % 2 == 0;
                case 2: return x % 3 == 0;
                case 3: return (x + y) % 3 == 0;
                case 4: return (x / 3 + y / 2) % 2 == 0;
                case 5: return x * y % 2 + x * y % 3 == 0;
                case 6: return (x * y % 2 + x * y % 3) % 2 == 0;
                default: return ((x + y) % 2 + x * y % 3) % 2 == 0;
            }
        }

        /// <summary>How hard a code is to read: long runs, squares, shapes like a corner, and too much of one color.</summary>
        static int Penalty(bool[,] code)
        {
            int size = code.GetLength(0), penalty = 0, dark = 0;
            for (int turn = 0; turn < 2; turn++)
                for (int a = 0; a < size; a++)
                {
                    var line = new StringBuilder();
                    for (int b = 0; b < size; b++) line.Append((turn == 0 ? code[a, b] : code[b, a]) ? '1' : '0');
                    string text = line.ToString();
                    for (int b = 0, run = 1; b < size; b++, run++)
                        if (b + 1 == size || text[b + 1] != text[b])
                        {
                            if (run >= 5) penalty += run - 2;
                            run = 0;
                        }
                    for (int b = 0; b + 11 <= size; b++)
                        if (text.Substring(b, 11) == "10111010000" || text.Substring(b, 11) == "00001011101") penalty += 40;
                }
            for (int y = 0; y < size; y++)
                for (int x = 0; x < size; x++)
                {
                    if (code[y, x]) dark++;
                    if (y + 1 < size && x + 1 < size && code[y, x] == code[y + 1, x] && code[y, x] == code[y, x + 1] && code[y, x] == code[y + 1, x + 1]) penalty += 3;
                }
            return penalty + Math.Abs(dark * 20 - size * size * 10) / (size * size) * 10;
        }
    }
}
