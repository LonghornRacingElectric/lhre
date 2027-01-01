using System;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;

namespace Lhre.Beam
{
    /// <summary>JSON as plain dictionaries and lists. A wrong type reads as null, never as an error,
    /// because the text comes from other computers.</summary>
    public static class Json
    {
        static JavaScriptSerializer New()
        {
            return new JavaScriptSerializer { MaxJsonLength = 32 << 20, RecursionLimit = 60 };
        }

        public static string Write(object value)
        {
            return New().Serialize(value);
        }

        /// <summary>Throws FormatException if the text is not JSON.</summary>
        public static object Read(string text)
        {
            if (string.IsNullOrWhiteSpace(text)) throw new FormatException("not JSON, but nothing");
            try { return New().DeserializeObject(text); }
            catch (Exception error)
            {
                if (error is ArgumentException || error is InvalidOperationException) throw new FormatException("not JSON", error);
                throw;
            }
        }

        static object Get(object from, string key)
        {
            var map = from as Dictionary<string, object>;
            object value;
            return map != null && map.TryGetValue(key, out value) ? value : null;
        }

        public static Dictionary<string, object> Map(object from, string key)
        {
            return Get(from, key) as Dictionary<string, object>;
        }

        public static IEnumerable List(object from, string key)
        {
            return Get(from, key) as object[] ?? new object[0];
        }

        public static string Text(object from, string key)
        {
            return Get(from, key) as string;
        }

        public static double? Number(object from, string key)
        {
            object value = Get(from, key);
            if (value is int || value is long || value is decimal || value is double) return Convert.ToDouble(value);
            return null;
        }
    }
}
